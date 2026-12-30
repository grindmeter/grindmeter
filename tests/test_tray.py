import sys

import pytest

from mctracker import tray
from mctracker.tray import AFK, ERROR, IDLE, PAUSED, PLAYING, Snapshot, Game

from test_tracker import gp, make, run_for, store, world  # noqa: F401 (fixtures)

PIL = pytest.importorskip("PIL")


def test_icons_differ_by_state():
    from PIL import Image
    from mctracker import tray_icons
    raw = {}
    for s in (IDLE, PLAYING, AFK, ERROR, PAUSED):
        ico = Image.open(tray_icons.icon_path(s))
        assert {(16, 16), (20, 20), (24, 24), (32, 32)} <= set(ico.info["sizes"])
        raw[s] = ico.convert("RGBA").tobytes()
    assert len(set(raw.values())) == 5


def test_snapshot_idle_then_playing_then_afk(store, world):
    world.t = 1_700_000_000.0     # époque réaliste : minuit local de 1970 n'existe pas sous Windows
    tr = make(store, world)
    tr.safe_tick()
    snap = tray.snapshot(tr, store, world.t, include_afk=False)
    assert snap.state == IDLE and snap.games == () and snap.today == 0
    assert "aucun jeu" in snap.tooltip()

    world.procs = [gp(ctime=world.t)]
    run_for(tr, world, 60)
    snap = tray.snapshot(tr, store, world.t, include_afk=False)
    assert snap.state == PLAYING
    assert snap.games == (Game("Vanilla Plus", "MENU", None, False),)
    assert "Vanilla Plus : MENU" in snap.tooltip()

    sid = next(iter(tr.active.values()))
    store.update_open_segment(sid, "MULTI", "2b2t.org", None, 1)
    snap = tray.snapshot(tr, store, world.t, include_afk=False)
    assert snap.state == AFK
    assert snap.status_line() == "Suivi : Vanilla Plus : MULTI 2b2t.org (AFK)"


def test_snapshot_error_wins(store, world):
    tr = make(store, world)
    world.procs = [gp()]
    tr.safe_tick()
    tr.error = "OperationalError: database is locked"
    snap = tray.snapshot(tr, store, world.t, include_afk=False)
    assert snap.state == ERROR and "database is locked" in snap.tooltip()
    tr.error = None
    tr.watch_errors[(10, 1000.0)] = "OSError: boom"
    assert tray.snapshot(tr, store, world.t, include_afk=False).state == ERROR


def test_tooltip_fits_windows_limit():
    games = tuple(Game(f"Instance très longue numéro {i}", "MULTI", "un.serveur.tres.long.example.org",
                       False) for i in range(4))
    snap = Snapshot(PLAYING, games, today=3 * 3600 + 120)
    tip = snap.tooltip()
    assert len(tip) <= tray.TOOLTIP_MAX
    assert tip.endswith("Aujourd'hui : 3h02m de jeu")


def test_today_line():
    assert Snapshot(IDLE, today=None).today_line() is None
    assert Snapshot(IDLE, today=5400).today_line() == "Aujourd'hui : 1h30m de jeu"



@pytest.mark.skipif(sys.platform != "win32", reason="tray.main importe pystray (Windows)")
def test_second_tray_instance_is_refused(cfg, tmp_path, monkeypatch):
    """Deux trays en même temps compteraient tout en double : le 2e s'arrête (message, sauf au démarrage
    de Windows) sans créer d'icône ni toucher à la base."""
    from mctracker import paths
    from mctracker.singleton import SingleInstance
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    paths.settings_file().write_text('{"language": "fr"}', encoding="utf-8")   # main() suit les réglages (sinon Windows)
    shown = []
    monkeypatch.setattr(tray, "message_box", lambda text, error=False: shown.append(text))
    monkeypatch.setattr(tray, "TrayApp", lambda **kw: pytest.fail("aucune 2e appli ne doit démarrer"))
    cfg["tracker"]["autostart"] = True
    with SingleInstance(paths.lock_file()):
        assert tray.main(cfg) == 2
        assert tray.main(cfg, at_login=True) == 2
    assert len(shown) == 1 and "tourne déjà" in shown[0]
    assert not paths.db_file().exists()
