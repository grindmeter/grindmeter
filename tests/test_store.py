import sqlite3

import pytest

from mctracker.store import SCHEMA_VERSION, Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    yield s
    s.close()


def _open(store, pid=10, ctime=1000.0, start=1000.0, **kw):
    return store.open_session(pid=pid, proc_ctime=ctime, start=start, instance="Vanilla Plus",
                              launcher="modrinth", **kw)


def test_schema_wal_and_version(tmp_path):
    path = tmp_path / "db.sqlite3"
    Store(path).close()
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    db.close()
    Store(path).close()  # réouverture sans erreur (schéma déjà là)


def test_refuses_newer_schema(tmp_path):
    path = tmp_path / "db.sqlite3"
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    db.close()
    with pytest.raises(RuntimeError):
        Store(path)


def test_open_heartbeat_close(store):
    sid = _open(store)
    (seg,) = store.segments(sid)
    assert (seg.state, seg.start, seg.end, seg.afk) == ("MENU", 1000.0, None, 0)
    store.heartbeat([sid], 1060.0)
    assert store.get_session(sid).heartbeat == 1060.0
    assert store.tracked_seconds(sid) == 60.0
    store.close_session(sid, 1065.0)
    s = store.get_session(sid)
    assert (s.end, s.heartbeat) == (1065.0, 1065.0)
    assert store.segments(sid)[0].end == 1065.0
    assert store.open_sessions() == []
    # un heartbeat après fermeture ne change rien
    store.heartbeat([sid], 2000.0)
    assert store.get_session(sid).heartbeat == 1065.0


def test_close_never_before_start(store):
    sid = _open(store, start=1000.0)
    store.close_session(sid, 900.0)
    assert store.get_session(sid).end == 1000.0


def test_new_segment_and_split(store):
    sid = _open(store)
    store.new_segment(sid, 1100.0, state="MULTI", server="2b2t.org", afk=0)
    store.split_segment(sid, 1200.0, 5000.0)
    segs = store.segments(sid)
    assert [(s.state, s.server, s.start, s.end) for s in segs] == [
        ("MENU", None, 1000.0, 1100.0),
        ("MULTI", "2b2t.org", 1100.0, 1200.0),
        ("MULTI", "2b2t.org", 5000.0, None),
    ]
    store.close_session(sid, 5100.0)
    # le trou 1200 -> 5000 n'est compté nulle part
    assert store.tracked_seconds(sid) == 300.0


def test_invalid_state(store):
    sid = _open(store)
    with pytest.raises(ValueError):
        store.new_segment(sid, 1100.0, state="AFK")
    # la transaction a été annulée : le segment MENU est toujours ouvert
    assert store.open_segment(sid).state == "MENU"


def test_repair_closes_dead_and_resumes_alive(store):
    dead = _open(store, pid=10, ctime=1000.0)
    store.heartbeat([dead], 1500.0)
    alive = _open(store, pid=11, ctime=1100.0, start=1100.0)
    store.heartbeat([alive], 1500.0)
    stale = _open(store, pid=12, ctime=1200.0, start=1200.0)
    store.heartbeat([stale], 1300.0)

    resumed = store.repair({(11, 1100.0), (12, 1200.0)}, now=1510.0, gap=15.0)

    assert {s.id for s in resumed} == {alive, stale}
    assert store.get_session(dead).end == 1500.0          # fermée au dernier heartbeat
    assert len(store.segments(alive)) == 1                # pas de trou -> on continue
    segs = store.segments(stale)                          # trou de 210 s -> segment coupé
    assert [(s.start, s.end) for s in segs] == [(1200.0, 1300.0), (1510.0, None)]


def test_repair_same_pid_different_process(store):
    sid = _open(store, pid=10, ctime=1000.0)
    store.heartbeat([sid], 1200.0)
    # PID réutilisé par un nouveau processus : l'ancienne session est close
    assert store.repair({(10, 9999.0)}, now=10_000.0, gap=15.0) == []
    assert store.get_session(sid).end == 1200.0


def test_last_end_for_process(store):
    assert store.last_end_for_process(10, 1000.0) is None
    sid = _open(store)
    store.close_session(sid, 1300.0)
    assert store.last_end_for_process(10, 1000.0) == 1300.0
    assert store.last_end_for_process(10, 2000.0) is None



def test_backup_failure_leaves_no_partial_file(tmp_path):
    """Disque plein pendant la sauvegarde avant import : pas de copie partielle laissée, l'erreur remonte."""
    import sqlite3
    st = Store(tmp_path / "db.sqlite3")
    real = st.db

    class FullDisk:
        def __getattr__(self, name):
            return getattr(real, name)

        def backup(self, out):
            out.execute("CREATE TABLE x (a)")
            raise sqlite3.OperationalError("database or disk is full")

    st.db = FullDisk()
    with pytest.raises(sqlite3.OperationalError):
        st.backup(tmp_path / "backups" / "b.sqlite3")
    assert list((tmp_path / "backups").iterdir()) == []
    st.db = real
    st.close()
