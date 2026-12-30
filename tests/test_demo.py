"""Base de démo : remplie, réaliste, et jamais sur disque."""
import datetime as dt

import pytest

from mctracker import cli, demo, paths, stats
from mctracker.store import Store

NOW = dt.datetime(2026, 11, 8, 23, 0).timestamp()


@pytest.fixture(scope="module")
def store():
    s = demo.demo_store(NOW)
    yield s
    s.close()


def test_demo_content(store):
    sl = stats.load(store)
    states = {s.state for s in sl}
    assert states == {"MENU", "SOLO", "MULTI", "QUEUE"}
    servers = stats.by_server(sl)
    assert {"2b2t.org", "mc.hypixel.net", "amis.aternos.me"} <= set(servers)
    assert servers["2b2t.org"].queue > 3600                     # file 2b2t
    assert stats.totals(sl).afk > 3600                           # AFK
    assert stats.totals(sl).unknown_afk > 0                      # sessions importées
    recent = [s for s in sl if s.source == "live" and s.afk is None]
    assert recent and NOW - max(s.start for s in recent) < 30 * 86400   # reconstituées, récentes
    assert len(stats.by_world(sl)) >= 3
    first = stats.day_of(min(s.start for s in sl))
    assert (stats.day_of(NOW) - first).days >= 35                # quelques semaines
    assert max(s.end for s in sl) <= NOW
    current, longest = stats.streak(stats.played_days(sl), stats.day_of(NOW))
    assert current >= 5 and longest >= current


def test_demo_is_deterministic():
    a, b = demo.demo_store(NOW), demo.demo_store(NOW)
    q = "SELECT state, server, world, afk, start, \"end\" FROM segments ORDER BY id"
    assert a.db.execute(q).fetchall() == b.db.execute(q).fetchall()


def test_demo_refuses_file_database(tmp_path):
    s = Store(tmp_path / "vraie.sqlite3")
    with pytest.raises(ValueError):
        demo.generate(s, NOW)
    assert s.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    s.close()


def test_mctime_demo_never_touches_real_db(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    real = paths.db_file()
    assert cli.main(["--demo", "week"]) == 0                     # pas de vraie base : marche quand même
    out = capsys.readouterr().out
    assert "démo" in out and "2b2t.org" in out
    assert not real.exists()
    # vraie base existante : ni lue ni modifiée
    Store(real).close()
    before = real.stat().st_mtime_ns, real.read_bytes()
    assert cli.main(["stats", "--demo"]) == 0
    assert (real.stat().st_mtime_ns, real.read_bytes()) == before
    assert list(tmp_path.iterdir()) == [real] or {p.name for p in tmp_path.iterdir()} <= {
        real.name, real.name + "-wal", real.name + "-shm"}
