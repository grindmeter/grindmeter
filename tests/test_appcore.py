import threading
import time

import pytest

from mctracker import config, paths
from mctracker.appcore import FATAL, GAME_DETECTED_PAUSED, AppCore, Event
from mctracker.settings import Settings
from mctracker.status import ERROR, IDLE, PAUSED, PLAYING, Game
from mctracker.store import Store

from test_tracker import gp


class FakeScanner:
    def __init__(self):
        self.procs = []

    def scan(self):
        return list(self.procs)


def wait_for(cond, timeout=20.0):     # large : runners CI Windows parfois lents
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    st = Settings(tmp_path / "settings.json")
    cfg = config.load(settings=st)
    cfg["tracker"]["poll_interval"] = 0.02
    cfg["import"]["auto"] = False
    scanner = FakeScanner()
    events, snaps = [], []
    core = AppCore(st, cfg=cfg, scanner_factory=lambda c: scanner,
                   store_factory=lambda: Store(paths.db_file()),
                   on_event=events.append, on_snapshot=snaps.append)
    core.scanner, core.events, core.snaps = scanner, events, snaps
    yield core
    core.stop()


def live(proc_ctime=None, **kw):
    return gp(ctime=proc_ctime or time.time() - 30, **kw)


def test_tracking_publishes_snapshots(env):
    env.scanner.procs = [live()]
    env.start()
    assert wait_for(lambda: env.snap.state == PLAYING)
    assert env.snap.games == (Game("Vanilla Plus", "MENU", None, False),)
    env.scanner.procs = []
    assert wait_for(lambda: env.snap.state == IDLE)


def test_off_stays_off_and_announces_game_once(env):
    env.settings.update(tracking_enabled=False)
    core = AppCore(env.settings, cfg=env.cfg, scanner_factory=lambda c: env.scanner,
                   store_factory=lambda: Store(paths.db_file()), on_event=env.events.append)
    assert core.tracking is False
    env.scanner.procs = [live(pid=7)]
    core.start()
    try:
        assert wait_for(lambda: len(env.events) == 1)
        time.sleep(0.15)
        assert env.events == [Event(GAME_DETECTED_PAUSED, {
            "instance": "Vanilla Plus", "pid": 7, "game_dir": r"C:\games\Vanilla Plus"})]
        assert core.snap.state == PAUSED
        s = Store(paths.db_file(), readonly=True)
        assert s.open_sessions() == []               # rien enregistré avant « Reprendre »
        s.close()
    finally:
        core.stop()


def test_resume_counts_from_process_start_and_pause_closes(env):
    start = time.time() - 100
    env.settings.update(tracking_enabled=False)
    core = AppCore(env.settings, cfg=env.cfg, scanner_factory=lambda c: env.scanner,
                   store_factory=lambda: Store(paths.db_file()), on_event=env.events.append)
    env.scanner.procs = [live(proc_ctime=start)]
    core.start()
    try:
        assert wait_for(lambda: core.snap.state == PAUSED and env.events)
        core.resume()
        assert Settings(env.settings.path).get("tracking_enabled") is True
        assert wait_for(lambda: core.snap.state == PLAYING)
        s = Store(paths.db_file(), readonly=True)
        (sess,) = s.open_sessions()
        s.close()
        assert sess.start == start                 # début = création du processus
        core.pause()
        assert Settings(env.settings.path).get("tracking_enabled") is False
        assert wait_for(lambda: core.snap.state == PAUSED)
        s = Store(paths.db_file(), readonly=True)
        assert s.open_sessions() == []             # pause : sessions fermées
        s.close()
        assert len(env.events) == 1                # le même jeu n'est pas re-signalé
    finally:
        core.stop()


def test_pause_resume_cycle_and_stop_closes_sessions(env):
    env.scanner.procs = [live()]
    env.start()
    assert wait_for(lambda: env.snap.state == PLAYING)
    env.pause()
    assert wait_for(lambda: env.snap.state == PAUSED)
    env.resume()
    assert wait_for(lambda: env.snap.state == PLAYING)
    env.stop()
    s = Store(paths.db_file(), readonly=True)
    assert s.open_sessions() == []
    s.close()


def test_settings_change_on_disk_is_applied(env, monkeypatch):
    monkeypatch.setattr("mctracker.appcore.CONFIG_CHECK", 0.0)
    changed = threading.Event()
    env._on_settings = changed.set
    env.start()
    assert wait_for(lambda: env.snap.state == IDLE)
    other = Settings(env.settings.path)           # « autre fenêtre » / édition à la main
    other.update(tracking_enabled=False, language="en")
    assert wait_for(lambda: env.snap.state == PAUSED)
    assert changed.is_set() and env.tracking is False
    from mctracker import i18n
    assert i18n.language() == "en"


def test_fatal_when_store_unavailable(env):
    def boom():
        raise OSError("disque plein")
    core = AppCore(env.settings, cfg=env.cfg, scanner_factory=lambda c: env.scanner,
                   store_factory=boom, on_event=env.events.append)
    core.start()
    core.stop()
    assert core.snap.state == ERROR and "disque plein" in core.snap.error
    assert [e.kind for e in env.events] == [FATAL]
