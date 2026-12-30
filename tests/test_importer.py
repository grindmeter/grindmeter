"""Import de l'historique (logs/*.log.gz, latest.log) : sessions, chaînes de minuit, silences,
pas de doublon avec le live, simulation sans écriture, sauvegarde, import auto."""
import datetime as dt
import gzip
import os
import sqlite3

import pytest

from conftest import FAKE_USERNAME
from mctracker import cli_tracker, importer as imp
from mctracker.importer import Importer, auto_import, clip, merge, subtract
from mctracker.store import SCHEMA_VERSION, Store
from mctracker.tracker import IMPORT_DELAY, Tracker

DAY = dt.date(2026, 9, 17)


def ts(day, hms):
    h, m, s = map(int, hms.split(":"))
    return dt.datetime.combine(day, dt.time(h, m, s)).timestamp()


def L(hms, body):
    return f"[{hms}] {body}"


LAUNCH = "[main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4"
SOLO = "[Server thread/INFO]: Starting integrated minecraft server version 1.21.10"
WORLD = "[Server thread/INFO]: Saving chunks for level 'ServerLevel[Life Word]'/minecraft:overworld"
SOLO_STOP = "[Server thread/INFO]: Stopping server"
CONNECT = "[Render thread/INFO]: Connecting to 2b2t.org, 25565"
JOINED = "[Render thread/INFO]: Loaded 628 advancements"
CHAT = f"[Render thread/INFO]: [System] [CHAT] <{FAKE_USERNAME}> salut"
NOISE = "[Render thread/INFO]: Resized a dynamic immediate buffer to 4096!"
STOP = "[Render thread/INFO]: Stopping!"


class GameDir:
    def __init__(self, root):
        self.path = root / "Instance Test"
        (self.path / "logs").mkdir(parents=True)

    def gz(self, name, lines, mtime):
        p = self.path / "logs" / name
        with gzip.open(p, "wt", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.utime(p, (mtime, mtime))
        return p

    def latest(self, lines, mtime):
        p = self.path / "logs" / "latest.log"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(p, (mtime, mtime))
        return p


@pytest.fixture
def game(tmp_path):
    return GameDir(tmp_path)


@pytest.fixture
def icfg(cfg, game):
    cfg = dict(cfg)
    cfg["instances"] = [{"path": str(game.path), "name": "Test", "launcher": "manual"}]
    return cfg


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    yield s
    s.close()


NOW = ts(DAY, "12:00:00") + 30 * 86400


def run(icfg, store, now=NOW):
    importer = Importer(icfg)
    plan = importer.plan(store, now=now)
    return importer, plan


def segs(session):
    return [(st, srv, w, afk) for st, srv, w, afk, *_ in session.segments]


# --- intervalles ------------------------------------------------------------------------

def test_subtract_clip_merge():
    assert subtract(0, 100, []) == [(0, 100)]
    assert subtract(0, 100, [(10, 20), (15, 30), (90, 200)]) == [(0, 10), (30, 90)]
    assert subtract(0, 100, [(-5, 500)]) == []
    s = [("MENU", None, None, None, 0, 10), ("SOLO", None, "w", None, 10, 50)]
    assert clip(s, 5, 20) == [("MENU", None, None, None, 5, 10), ("SOLO", None, "w", None, 10, 20)]
    assert merge([("MENU", None, None, None, 0, 10), ("MENU", None, None, None, 10, 20)]) == \
        [("MENU", None, None, None, 0, 20)]


# --- une partie -------------------------------------------------------------------------

def test_simple_solo_game(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [
        L("18:00:00", LAUNCH), L("18:01:00", SOLO), L("18:01:05", WORLD), L("18:10:00", NOISE),
        L("18:20:00", SOLO_STOP), L("18:21:00", STOP)], ts(DAY, "19:00:00"))
    _, plan = run(icfg, store)
    assert len(plan.sessions) == 1
    s = plan.sessions[0]
    assert (s.start, s.end) == (ts(DAY, "18:00:00"), ts(DAY, "18:21:00"))
    assert (s.instance, s.mc_version, s.loader, s.loader_version) == ("Test", "1.21.10", "fabric", "0.18.4")
    # le nom du monde, arrivé après le début du solo, vaut pour tout le segment
    assert segs(s) == [("MENU", None, None, None), ("SOLO", None, "Life Word", None),
                       ("MENU", None, None, None)]
    assert s.segments[1][4:] == (ts(DAY, "18:01:00"), ts(DAY, "18:20:00"))
    assert [f.status for f in plan.files] == ["imported"]


def test_midnight_split_is_one_session_and_keeps_state(icfg, store, game):
    nxt = DAY + dt.timedelta(days=1)
    game.gz("2026-09-17-1.log.gz", [
        L("23:00:00", LAUNCH), L("23:01:00", CONNECT), L("23:01:02", JOINED), L("23:25:00", NOISE),
        L("23:50:00", NOISE)],
        ts(nxt, "00:05:00"))
    # coupure de minuit : le fichier suivant ne commence pas par une ligne de lancement
    game.gz("2026-09-18-1.log.gz", [L("00:05:00", NOISE), L("00:30:00", NOISE), L("00:31:00", STOP)],
            ts(nxt, "10:00:00"))
    game.gz("2026-09-18-2.log.gz", [L("10:00:00", LAUNCH), L("10:05:00", STOP)], ts(nxt, "11:00:00"))
    _, plan = run(icfg, store)
    assert len(plan.sessions) == 2
    s = plan.sessions[0]
    assert s.files == ["2026-09-17-1.log.gz", "2026-09-18-1.log.gz"]
    assert (s.start, s.end) == (ts(DAY, "23:00:00"), ts(nxt, "00:31:00"))
    assert segs(s) == [("MENU", None, None, None), ("MULTI", "2b2t.org", None, None)]
    assert s.segments[1][4:] == (ts(DAY, "23:01:00"), ts(nxt, "00:31:00"))
    assert plan.sessions[1].start == ts(nxt, "10:00:00")


def test_failed_reconnect_burst_not_counted(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [
        L("18:00:00", LAUNCH), L("18:01:00", CONNECT), L("18:01:05", CONNECT), L("18:01:10", CONNECT),
        L("18:10:00", NOISE), L("18:11:00", CONNECT), L("18:11:02", CHAT), L("18:20:00", STOP)],
        ts(DAY, "19:00:00"))
    _, plan = run(icfg, store)
    s = plan.sessions[0]
    assert segs(s) == [("MENU", None, None, None), ("MULTI", "2b2t.org", None, None)]
    assert s.segments[1][4:] == (ts(DAY, "18:11:00"), ts(DAY, "18:20:00"))


def test_queue_confirms_connection(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [
        L("18:00:00", LAUNCH), L("18:01:00", CONNECT),
        L("18:01:01", "[Render thread/INFO]: [System] [CHAT] Queued for server 2b2t."),
        L("18:30:00", "[Render thread/INFO]: [System] [CHAT] Connected to the server."),
        L("18:40:00", STOP)], ts(DAY, "19:00:00"))
    _, plan = run(icfg, store)
    assert segs(plan.sessions[0]) == [("MENU", None, None, None), ("MULTI", "2b2t.org", None, None),
                                      ("QUEUE", "2b2t.org", None, None), ("MULTI", "2b2t.org", None, None)]


@pytest.mark.parametrize("mode", ["afk", "hole", "count"])
def test_long_silence(icfg, store, game, mode):
    icfg["import"] = {**icfg["import"], "silence": mode, "silence_minutes": 30}
    game.gz("2026-09-17-1.log.gz", [
        L("10:00:00", LAUNCH), L("10:01:00", SOLO), L("10:20:00", NOISE),       # 19 min : joué
        L("15:00:00", NOISE), L("15:10:00", SOLO_STOP), L("15:11:00", STOP)], ts(DAY, "16:00:00"))
    _, plan = run(icfg, store)
    s = plan.sessions[0]
    solo = [x for x in s.segments if x[0] == "SOLO"]
    if mode == "afk":
        assert [(x[3], x[4], x[5]) for x in solo] == [
            (None, ts(DAY, "10:01:00"), ts(DAY, "10:20:00")),
            (1, ts(DAY, "10:20:00"), ts(DAY, "15:00:00")),
            (None, ts(DAY, "15:00:00"), ts(DAY, "15:10:00"))]
        assert plan.silence == ts(DAY, "15:00:00") - ts(DAY, "10:20:00")
    elif mode == "hole":
        assert [(x[3], x[4], x[5]) for x in solo] == [
            (None, ts(DAY, "10:01:00"), ts(DAY, "10:20:00")),
            (None, ts(DAY, "15:00:00"), ts(DAY, "15:10:00"))]
    else:
        assert [(x[3], x[4], x[5]) for x in solo] == [(None, ts(DAY, "10:01:00"), ts(DAY, "15:10:00"))]


def test_corrupt_and_empty_files(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    bad = game.path / "logs" / "2026-09-17-2.log.gz"
    data = (game.path / "logs" / "2026-09-17-1.log.gz").read_bytes()
    bad.write_bytes(data[:12] + b"\x00garbage" * 20)
    os.utime(bad, (ts(DAY, "12:00:00"),) * 2)
    game.gz("2026-09-17-3.log.gz", ["", "\tat x.y(Z.java:1)"], ts(DAY, "13:00:00"))
    _, plan = run(icfg, store)
    status = {f.file.name: f.status for f in plan.files}
    assert status == {"2026-09-17-1.log.gz": "imported", "2026-09-17-2.log.gz": "unreadable",
                      "2026-09-17-3.log.gz": "empty"}
    assert len(plan.sessions) == 1


def test_never_stores_player_name_or_chat(icfg, store, game, tmp_path):
    game.gz("2026-09-17-1.log.gz", [
        L("10:00:00", LAUNCH), L("10:00:01", f"[Render thread/INFO]: Setting user: {FAKE_USERNAME}"),
        L("10:01:00", CONNECT), L("10:01:01", CHAT), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    importer, plan = run(icfg, store)
    importer.apply(store, plan, now=NOW)
    store.close()
    raw = (tmp_path / "db.sqlite3").read_bytes() + b"".join(
        p.read_bytes() for p in tmp_path.glob("db.sqlite3-*"))
    assert FAKE_USERNAME.encode() not in raw and b"salut" not in raw


# --- pas de doublon ---------------------------------------------------------------------

def test_apply_then_nothing_new(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    importer, plan = run(icfg, store)
    assert importer.apply(store, plan, now=NOW) == 1
    _, again = run(icfg, store)
    assert again.files == [] and again.sessions == [] and again.known == 1
    # même si la table des fichiers était perdue, la session existante empêche le doublon
    store.db.execute("DELETE FROM import_files")
    importer, again = run(icfg, store)
    assert again.sessions == [] and [f.status for f in again.files] == ["covered"]
    rows = store.db.execute("SELECT source, pid, afk FROM sessions JOIN segments ON session_id = sessions.id").fetchall()
    assert rows == [("import", None, None)]


def test_live_session_covers_file(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    sid = store.open_session(pid=1, proc_ctime=ts(DAY, "09:59:59"), start=ts(DAY, "09:59:59"),
                             instance="Test", game_dir=str(game.path))
    store.close_session(sid, ts(DAY, "10:30:03"))
    _, plan = run(icfg, store)
    assert plan.sessions == [] and [f.status for f in plan.files] == ["covered"]


def test_tracker_crash_mid_game_rest_is_caught_up(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [
        L("10:00:00", LAUNCH), L("10:01:00", SOLO), L("10:10:00", NOISE), L("10:40:00", NOISE),
        L("11:00:00", SOLO_STOP), L("11:01:00", STOP)], ts(DAY, "12:00:00"))
    # tracker planté à 10:20 : session live fermée à son dernier heartbeat
    sid = store.open_session(pid=1, proc_ctime=ts(DAY, "10:00:00"), start=ts(DAY, "10:00:00"),
                             instance="Test", game_dir=str(game.path).upper())   # casse Windows
    store.close_session(sid, ts(DAY, "10:20:00"))
    importer, plan = run(icfg, store)
    assert len(plan.sessions) == 1
    s = plan.sessions[0]
    assert s.start == ts(DAY, "10:20:00") + imp.MARGIN and s.end == ts(DAY, "11:01:00")
    assert s.segments[0][0] == "SOLO"     # état reconstitué depuis le début de la partie


def test_latest_log_of_closed_game_then_rotated(icfg, store, game):
    lines = [L("10:00:00", LAUNCH), L("10:30:00", STOP)]
    game.latest(lines, ts(DAY, "10:30:00"))
    importer, plan = run(icfg, store)
    assert [s.start for s in plan.sessions] == [ts(DAY, "10:00:00")]
    importer.apply(store, plan, now=NOW)
    # au lancement suivant, log4j l'archive : même contenu, rien de nouveau
    (game.path / "logs" / "latest.log").rename(game.path / "logs" / "2026-09-17-1.log.gz.tmp")
    game.gz("2026-09-17-1.log.gz", lines, ts(DAY, "18:00:00"))
    (game.path / "logs" / "2026-09-17-1.log.gz.tmp").unlink()
    _, again = run(icfg, store)
    assert again.sessions == [] and [f.status for f in again.files] == ["covered"]


def test_latest_log_skipped_while_game_runs(icfg, store, game):
    game.latest([L("10:00:00", LAUNCH), L("10:30:00", NOISE)], ts(DAY, "10:30:00"))
    store.open_session(pid=1, proc_ctime=ts(DAY, "10:00:00"), start=ts(DAY, "10:00:00"),
                       instance="Test", game_dir=str(game.path))
    _, plan = run(icfg, store)
    assert plan.files == [] and plan.waiting == 1


def test_recent_file_waits(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    _, plan = run(icfg, store, now=ts(DAY, "11:00:30"))
    assert plan.files == [] and plan.waiting == 1


def test_latest_log_day_from_mtime(icfg, store, game):
    # contenu commencé la veille au soir (pas de coupure de minuit) : écrit pour la dernière fois à 00:30
    nxt = DAY + dt.timedelta(days=1)
    game.latest([L("23:00:00", LAUNCH), L("00:30:00", STOP)], ts(nxt, "00:30:00"))
    _, plan = run(icfg, store)
    assert (plan.sessions[0].start, plan.sessions[0].end) == (ts(DAY, "23:00:00"), ts(nxt, "00:30:00"))


# --- base : migration, écriture concurrente -------------------------------------------------

def test_migration_v1_to_v2(tmp_path):
    path = tmp_path / "old.sqlite3"
    s = Store(path)
    s.db.execute("DROP TABLE import_files")
    s.db.execute("PRAGMA user_version=1")
    s.close()
    ro = Store(path, readonly=True)
    assert ro.has_import_files() is False and ro.import_files("x") == {}   # v1 en lecture seule
    ro.close()
    s = Store(path)
    assert s.db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
    assert s.has_import_files() is False
    s.close()


def test_apply_rechecks_overlap(icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    importer, plan = run(icfg, store)
    importer.apply(store, plan, now=NOW)
    plan.sessions[0].import_key = "autre-clé"       # même partie, plan calculé en double
    assert importer.apply(store, plan, now=NOW) == 0


# --- CLI : simulation, sauvegarde ------------------------------------------------------------

@pytest.fixture
def home(tmp_path, monkeypatch, icfg):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(cli_tracker.config, "load", lambda *a, **k: icfg)
    return tmp_path / "home"


def test_dry_run_writes_nothing(home, game, capsys):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:01:00", CONNECT), L("10:01:01", JOINED),
                                    L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    Store(home / "mctracker.sqlite3").close()
    before = sqlite3.connect(home / "mctracker.sqlite3").execute("SELECT COUNT(*) FROM sessions").fetchone()
    assert cli_tracker.main(["import", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "SIMULATION" in out and "Sessions : 1" in out and "2b2t.org" in out and "Test" in out
    db = sqlite3.connect(home / "mctracker.sqlite3")
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == before == (0,)
    assert db.execute("SELECT COUNT(*) FROM import_files").fetchone() == (0,)
    assert not (home / "backups").exists()


def test_dry_run_without_database(home, game, capsys):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    assert cli_tracker.main(["import", "--dry-run", "-v"]) == 0
    assert "Sessions : 1" in capsys.readouterr().out
    assert not (home / "mctracker.sqlite3").exists()


def test_real_import_makes_backup(home, game, capsys):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    s = Store(home / "mctracker.sqlite3")
    s.open_session(pid=1, proc_ctime=1.0, start=1.0, instance="avant")
    s.close()
    assert cli_tracker.main(["import"]) == 0
    backups = list((home / "backups").glob("mctracker-*-avant-import.sqlite3"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT instance, source FROM sessions").fetchall() == [("avant", "live")]
    db = sqlite3.connect(home / "mctracker.sqlite3")
    assert db.execute("SELECT COUNT(*) FROM sessions WHERE source = 'import'").fetchone() == (1,)
    assert cli_tracker.main(["import"]) == 0              # relancé : rien de nouveau, pas de sauvegarde
    assert "Rien de nouveau" in capsys.readouterr().out
    assert len(list((home / "backups").glob("*.sqlite3"))) == 1


def test_backups_are_pruned(home, store):
    for i in range(imp.KEEP_BACKUPS + 3):
        (home / "backups").mkdir(parents=True, exist_ok=True)
        (home / "backups" / f"mctracker-2020010{i:02d}-avant-import.sqlite3").write_bytes(b"")
    imp.backup(store)
    assert len(list((home / "backups").glob("mctracker-*.sqlite3"))) == imp.KEEP_BACKUPS


# --- import auto -------------------------------------------------------------------------

def test_auto_import_only_after_first_manual_import(home, icfg, store, game):
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    importer = Importer(icfg)
    assert auto_import(store, importer) == 0
    assert store.db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
    importer.apply(store, importer.plan(store))              # « mctracker import » manuel
    game.gz("2026-09-18-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)],
            ts(DAY + dt.timedelta(days=1), "11:00:00"))
    assert auto_import(store, importer) == 1
    assert len(list((home / "backups").glob("*.sqlite3"))) == 1
    icfg["import"] = {**icfg["import"], "auto": False}
    game.gz("2026-09-19-1.log.gz", [L("10:00:00", LAUNCH), L("10:30:00", STOP)],
            ts(DAY + dt.timedelta(days=2), "11:00:00"))
    assert auto_import(store, Importer(icfg)) == 0


def test_tracker_runs_import_at_start_and_after_launch(store):
    from test_tracker import World, gp
    world = World()
    calls = []

    def importer():
        calls.append((world.t, [s.id for s in store.open_sessions()]))

    world.procs = [gp(ctime=900.0)]
    tr = Tracker(store, world.scan, interval=5, gap_factor=3, clock=world.clock, importer=importer)
    tr.start()
    assert len(calls) == 1 and calls[0][1] != []       # après la prise en charge du jeu en cours
    world.procs = [gp(ctime=900.0), gp(pid=11, ctime=1004.0, name="Autre")]
    world.t += 5
    tr.tick()
    t_launch = world.t
    while world.t < t_launch + IMPORT_DELAY + 10:
        world.t += 5
        tr.tick()
    assert len(calls) == 2 and calls[1][0] >= t_launch + IMPORT_DELAY


def test_tracker_survives_import_error(store):
    from test_tracker import World
    world = World()

    def boom():
        raise RuntimeError("disque plein")

    tr = Tracker(store, world.scan, interval=5, gap_factor=3, clock=world.clock, importer=boom)
    tr.safe_tick()
    assert tr.error is None and tr.last_tick is not None


# --- nom d'instance pour le .minecraft partagé ---------------------------------------------

def test_identify_logged_official_profiles(cfg, tmp_path):
    import json

    from mctracker.discovery import InstanceResolver
    mc = tmp_path / ".minecraft"
    mc.mkdir()
    (mc / "launcher_profiles.json").write_text(json.dumps({"profiles": {
        "a": {"name": "OptiFine", "lastVersionId": "1.21.10-OptiFine_HD_U_J7_pre11", "lastUsed": "2026"},
        "b": {"name": "fabric-loader-1.21.10", "lastVersionId": "fabric-loader-0.18.4-1.21.10",
              "lastUsed": "2026"},
        "c": {"name": "2b2t", "gameDir": str(mc / "2b2t"), "lastVersionId": "fabric-loader-0.18.4-1.21.10"},
    }}), encoding="utf-8")
    r = InstanceResolver(cfg, official_dir=str(mc))
    assert r.identify_logged(str(mc), None, "optifine", None).name == "OptiFine"
    assert r.identify_logged(str(mc), "1.21.10", "Fabric", "0.18.4").name == "fabric-loader-1.21.10"
    assert r.identify_logged(str(mc), "1.21.10", "Fabric", "0.17.0").name == "fabric-loader-1.21.10"
    assert r.identify_logged(str(mc), "1.20.1", "Fabric", "0.15.0").name == "fabric-loader-0.15.0-1.20.1"
    assert r.identify_logged(str(mc), None, None, None).name == "Minecraft"
    assert r.identify_logged(str(mc / "2b2t"), "1.21.10", "Fabric", "0.18.4").name == "2b2t"


# --- .log.gz abîmés : récupération de la partie lisible -----------------------------------

def _many(n, start_h=10):
    return [L(f"{start_h + i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}", NOISE + f" {i}")
            for i in range(n)]


def test_truncated_gzip_keeps_lines_before_cut(tmp_path):
    lines = [L("10:00:00", LAUNCH)] + _many(5000)[1:]
    p = tmp_path / "a.log.gz"
    p.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode()))
    full = p.read_bytes()
    p.write_bytes(full[:len(full) // 2])
    got, err = imp.read_lines(p)
    assert err == "gzip tronqué"
    assert len(got) > 1000 and got == lines[:len(got)]       # lignes complètes, dans l'ordre


def test_damaged_middle_keeps_lines_before_error(tmp_path):
    lines = _many(20000)
    p = tmp_path / "b.log.gz"
    raw = bytearray(gzip.compress(("\n".join(lines) + "\n").encode()))
    cut = int(len(raw) * 0.6)
    raw[cut:cut + 32] = b"\xff" * 32           # octets abîmés au milieu du flux compressé
    p.write_bytes(bytes(raw))
    with pytest.raises(Exception):              # gzip.open ne lit pas ce fichier jusqu'au bout
        with gzip.open(p, "rt") as fh:
            fh.read()
    got, err = imp.read_lines(p)
    assert err and err.startswith("gzip corrompu")
    half = len(lines) // 2
    assert len(got) >= half and got[:half] == lines[:half]   # tout le début est récupéré


def test_all_zero_gzip_is_unreadable(tmp_path):
    p = tmp_path / "c.log.gz"
    p.write_bytes(b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff" + bytes(4938))   # cas réel
    got, err = imp.read_lines(p)
    assert got == [] and err.startswith("gzip corrompu")


def test_multi_member_and_trailing_padding(tmp_path):
    p = tmp_path / "d.log.gz"
    p.write_bytes(gzip.compress(b"[10:00:00] a\n") + gzip.compress(b"[10:00:01] b\n") + bytes(16))
    assert imp.read_lines(p) == (["[10:00:00] a", "[10:00:01] b"], None)


def test_partially_readable_file_is_imported(icfg, store, game):
    lines = [L("10:00:00", LAUNCH), L("10:01:00", SOLO)] + _many(3000, 10)[120:] + [L("12:00:00", STOP)]
    p = game.gz("2026-09-17-1.log.gz", lines, ts(DAY, "13:00:00"))
    full = p.read_bytes()
    p.write_bytes(full[:len(full) // 2])
    os.utime(p, (ts(DAY, "13:00:00"),) * 2)
    _, plan = run(icfg, store)
    assert len(plan.sessions) == 1 and plan.files[0].status == "imported" and plan.files[0].error
    assert plan.sessions[0].segments[-1][0] == "SOLO"


def test_old_unreadable_rows_are_retried_once(icfg, store, game):
    lines = [L("10:00:00", LAUNCH)] + _many(3000, 10)[1:]
    p = game.gz("2026-09-17-1.log.gz", lines, ts(DAY, "13:00:00"))
    full = p.read_bytes()
    p.write_bytes(full[:len(full) // 2])
    os.utime(p, (ts(DAY, "13:00:00"),) * 2)
    st = p.stat()
    store.record_import_file(dir_key=imp.norm(str(game.path)), name=p.name, size=st.st_size,
                             mtime=st.st_mtime, status="unreadable", start=None, end=None,
                             now=imp.SALVAGE_SINCE - 86400)          # ancien lecteur
    importer, plan = run(icfg, store)
    assert len(plan.sessions) == 1
    importer.apply(store, plan, now=imp.SALVAGE_SINCE + 10)
    _, again = run(icfg, store)
    assert again.files == []
