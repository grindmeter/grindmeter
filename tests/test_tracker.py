import threading

import pytest

from mctracker.detect import GameProcess
from mctracker.singleton import AlreadyRunning, SingleInstance
from mctracker.store import Store
from mctracker.tracker import Tracker


def gp(pid=10, ctime=1000.0, name="Vanilla Plus"):
    return GameProcess(pid=pid, create_time=ctime, exe="javaw.exe", instance_key=name.lower(),
                       game_dir=rf"C:\games\{name}", instance_name=name, launcher="modrinth",
                       mc_version="26.2", loader="fabric", loader_version="0.20.1")


class World:
    """Horloge et liste de processus pilotées par le test."""

    def __init__(self, t=1000.0):
        self.t = t
        self.procs: list[GameProcess] = []

    def clock(self):
        return self.t

    def scan(self):
        return list(self.procs)


@pytest.fixture
def world():
    return World()


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    yield s
    s.close()


def make(store, world):
    return Tracker(store, world.scan, interval=5, gap_factor=3, clock=world.clock)


def run_for(tr, world, seconds, step=5):
    for _ in range(int(seconds // step)):
        world.t += step
        tr.tick()


def test_game_session_lifecycle(store, world):
    tr = make(store, world)
    world.t = 1010.0
    tr.start()
    assert store.open_sessions() == []
    world.procs = [gp(ctime=1012.0)]
    world.t = 1015.0
    tr.tick()
    (s,) = store.open_sessions()
    assert s.start == 1012.0  # début = création du processus
    assert (s.instance, s.launcher, s.mc_version, s.loader) == ("Vanilla Plus", "modrinth", "26.2", "fabric")
    run_for(tr, world, 60)
    assert store.get_session(s.id).heartbeat == 1075.0
    world.procs = []
    world.t = 1080.0
    tr.tick()
    s = store.get_session(s.id)
    assert s.end == 1080.0
    assert store.tracked_seconds(s.id) == 68.0


def test_two_instances_at_once(store, world):
    tr = make(store, world)
    world.procs = [gp(10, 1000.0, "Vanilla Plus"), gp(11, 1000.0, "2b2t")]
    tr.start()
    run_for(tr, world, 30)
    world.procs = [gp(10, 1000.0, "Vanilla Plus")]
    run_for(tr, world, 30)
    sessions = {s.instance: s for s in store.recent_sessions()}
    assert sessions["2b2t"].end == 1035.0  # vu disparu au cycle suivant
    assert sessions["Vanilla Plus"].end is None
    assert sessions["Vanilla Plus"].heartbeat == 1060.0


def test_sleep_gap_splits_segment_but_keeps_session(store, world):
    tr = make(store, world)
    world.procs = [gp()]
    tr.start()
    run_for(tr, world, 100)          # 1000 -> 1100
    world.t = 1100.0 + 3600          # le PC dort une heure
    tr.tick()
    run_for(tr, world, 50)
    (s,) = store.open_sessions()
    segs = store.segments(s.id)
    assert [(x.start, x.end) for x in segs] == [(1000.0, 1100.0), (4700.0, None)]
    assert store.tracked_seconds(s.id) == 150.0


def test_game_closed_during_sleep_ends_at_last_heartbeat(store, world):
    tr = make(store, world)
    world.procs = [gp()]
    tr.start()
    run_for(tr, world, 100)
    world.procs = []
    world.t += 3600
    tr.tick()
    (s,) = store.recent_sessions()
    assert s.end == 1100.0
    assert store.tracked_seconds(s.id) == 100.0


def test_short_lag_is_not_a_gap(store, world):
    tr = make(store, world)
    world.procs = [gp()]
    tr.start()
    world.t += 14                     # < 3 × 5 s
    tr.tick()
    (s,) = store.open_sessions()
    assert len(store.segments(s.id)) == 1


def test_tracker_crash_then_restart(store, world):
    tr = make(store, world)
    world.procs = [gp(10), gp(11, 1000.0, "2b2t")]
    tr.start()
    run_for(tr, world, 60)            # heartbeat 1060, puis le tracker meurt sans shutdown()
    world.procs = [gp(10)]            # 2b2t a été fermé pendant que le tracker était mort
    world.t = 1200.0

    tr2 = make(store, world)
    tr2.start()
    by_name = {s.instance: s for s in store.recent_sessions()}
    assert by_name["2b2t"].end == 1060.0                 # fermée au dernier heartbeat
    vp = by_name["Vanilla Plus"]
    assert vp.end is None                                 # le jeu tourne encore : reprise
    assert len(store.recent_sessions()) == 2              # aucune session en double
    segs = store.segments(vp.id)
    assert [(x.start, x.end) for x in segs] == [(1000.0, 1060.0), (1200.0, None)]


def test_power_loss(store, world):
    tr = make(store, world)
    world.procs = [gp()]
    tr.start()
    run_for(tr, world, 300)
    # coupure de courant, redémarrage le lendemain : plus aucun jeu
    world.procs = []
    world.t = 100_000.0
    make(store, world).start()
    (s,) = store.recent_sessions()
    assert s.end == 1300.0


def test_graceful_stop_and_restart_no_overlap(store, world):
    tr = make(store, world)
    world.procs = [gp()]
    tr.start()
    run_for(tr, world, 50)
    tr.shutdown()                     # Ctrl+C sur le tracker, le jeu continue
    world.t = 1080.0
    tr2 = make(store, world)
    tr2.start()
    first, second = sorted(store.recent_sessions(), key=lambda s: s.start)
    assert first.end == 1050.0
    assert second.start == 1080.0     # pas depuis la création du processus : pas de double comptage
    assert second.end is None


def test_pid_reuse_is_a_new_session(store, world):
    tr = make(store, world)
    world.procs = [gp(10, 1000.0)]
    tr.start()
    run_for(tr, world, 20)
    world.procs = [gp(10, 1022.0)]    # même PID, autre processus
    run_for(tr, world, 10)
    old, new = sorted(store.recent_sessions(), key=lambda s: s.start)
    assert old.end == 1025.0
    assert new.start == 1022.0 and new.end is None


def test_scan_error_does_not_kill_loop(tmp_path):
    calls = {"n": 0}
    holder: dict[str, Tracker] = {}

    def scan():
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("psutil a planté")
        if calls["n"] >= 4:
            holder["tr"].stop()
        return [gp()]

    def target():
        store = Store(tmp_path / "db.sqlite3")  # connexion propre au thread du tracker
        holder["tr"] = Tracker(store, scan, interval=0.01)
        holder["tr"].run()
        store.close()

    t = threading.Thread(target=target)
    t.start()
    t.join(5)
    assert not t.is_alive()
    assert calls["n"] >= 4
    store = Store(tmp_path / "db.sqlite3")
    (s,) = store.recent_sessions()
    assert s.end is not None          # arrêt propre -> session fermée
    store.close()


def test_single_instance_lock(tmp_path):
    path = tmp_path / "tracker.lock"
    with SingleInstance(path):
        with pytest.raises(AlreadyRunning):
            SingleInstance(path).acquire()
    with SingleInstance(path):        # libéré -> réacquis
        pass


def test_safe_tick_records_error_and_recovers(store, world):
    seen = []
    tr = Tracker(store, world.scan, interval=5, gap_factor=3, clock=world.clock,
                 on_tick=lambda t: seen.append(t.error))
    tr.safe_tick()
    calls = {"n": 0}

    def broken():
        calls["n"] += 1
        raise OSError("scan cassé")
    tr.scan = broken
    world.t += 5
    tr.safe_tick()                      # ne lève pas
    assert tr.error == "OSError: scan cassé"
    tr.scan = world.scan
    world.t += 5
    tr.safe_tick()
    assert tr.error is None
    assert seen == [None, "OSError: scan cassé", None]


def test_failed_start_is_retried_after_interval(store, world):
    tr = make(store, world)
    tr.scan = lambda: (_ for _ in ()).throw(OSError("pas encore"))
    tr.safe_tick()
    assert tr.last_tick is None and tr.error
    assert tr._sleep_time() == 5        # pas de boucle folle
    tr.scan = world.scan
    tr.safe_tick()
    assert tr.last_tick is not None and tr.error is None


def test_watch_error_is_tracked_per_instance(store, world):
    class BadWatch:
        def tick(self, store, now):
            raise RuntimeError("log illisible")

        def forget(self):
            pass

    class Obs:
        def begin_tick(self, now):
            pass

        def watch(self, **kw):
            return BadWatch()

    tr = Tracker(store, world.scan, interval=5, gap_factor=3, clock=world.clock, observer=Obs())
    world.procs = [gp()]
    tr.safe_tick()
    assert tr.watch_errors == {(10, 1000.0): "RuntimeError: log illisible"}
    world.procs = []
    world.t += 5
    tr.safe_tick()
    assert tr.watch_errors == {}


# --- cas limites (revue du 18/11/2026) -----------------------------------------------------

def test_clock_going_back_never_moves_heartbeat_back_nor_overlaps(store, world):
    tr = make(store, world)
    world.procs = [gp(ctime=1000.0)]
    world.t = 1000.0
    tr.start()
    run_for(tr, world, 60)                       # jusqu'à 1060
    (s,) = store.open_sessions()
    world.t = 1060.0 - 3600                      # horloge reculée d'1 h
    for _ in range(10):
        world.t += 5
        tr.safe_tick()
    assert tr.error is None
    assert store.get_session(s.id).heartbeat == 1060.0      # bloqué, jamais en arrière
    assert tr._sleep_time() <= tr.interval                   # pas de sommeil d'1 h
    world.t = 1062.0                                         # l'horloge rattrape
    tr.tick()
    world.t = 1067.0
    tr.tick()
    assert store.get_session(s.id).heartbeat == 1067.0
    segs = store.segments(s.id)
    assert all(a.end is None or a.end <= b.start for a, b in zip(segs, segs[1:]))
    assert store.tracked_seconds(s.id) == pytest.approx(67.0)


def test_clock_back_while_tracker_was_stopped(store, world):
    tr = make(store, world)
    world.procs = [gp(ctime=1000.0)]
    world.t = 1000.0
    tr.start()
    run_for(tr, world, 30)                       # heartbeat 1030
    (s,) = store.open_sessions()
    tr2 = make(store, world)                     # tracker relancé, horloge reculée
    world.t = 900.0
    tr2.start()
    assert store.get_session(s.id).heartbeat >= 1030.0
    world.t = 905.0
    tr2.tick()
    assert store.get_session(s.id).heartbeat == 1030.0


def test_session_still_closed_when_db_was_locked_at_game_exit(tmp_path, world):
    import sqlite3
    store = Store(tmp_path / "db.sqlite3")
    store.db.execute("PRAGMA busy_timeout=50")
    tr = make(store, world)
    world.procs = [gp(ctime=1000.0)]
    world.t = 1000.0
    tr.start()
    run_for(tr, world, 20)
    (s,) = store.open_sessions()
    other = sqlite3.connect(tmp_path / "db.sqlite3", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")              # un autre programme tient la base
    world.procs = []
    world.t += 5
    tr.safe_tick()
    assert tr.error and "locked" in tr.error
    other.execute("ROLLBACK")
    other.close()
    world.t += 5
    tr.safe_tick()
    assert tr.error is None
    assert store.get_session(s.id).end is not None            # fermée au cycle suivant
    assert store.open_sessions() == []
    store.close()
