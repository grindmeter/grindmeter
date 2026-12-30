"""Migration v0.1 -> Grindmeter, sur une copie FABRIQUÉE de données v0.1 (jamais les vraies)."""
import sqlite3
import sys

import pytest

from mctracker import migration, paths
from mctracker.appcore import V01_RUNNING, AppCore
from mctracker.settings import Settings
from mctracker.singleton import SingleInstance
from mctracker.status import ERROR, Snapshot
from mctracker.store import Store


@pytest.fixture
def homes(tmp_path, monkeypatch):
    new, old = tmp_path / "grindmeter", tmp_path / "mc-tracker-v01"
    monkeypatch.setenv("MCTRACKER_HOME", str(new))
    monkeypatch.setenv("MCTRACKER_LEGACY_HOME", str(old))
    old.mkdir()
    return new, old


def fake_v01_db(path, sessions=3):
    store = Store(path)
    for i in range(sessions):
        sid = store.open_session(pid=100 + i, proc_ctime=1000.0 + i, start=1_700_000_000 + i * 10_000,
                                 instance=f"Inst{i}", game_dir=f"C:\\g{i}", launcher="Modrinth")
        store.new_segment(sid, 1_700_000_100 + i * 10_000, state="MULTI", server="2b2t.org")
        store.close_session(sid, 1_700_005_000 + i * 10_000)
    store.close()


def test_paths_never_alias_v2_under_home(tmp_path, monkeypatch):
    monkeypatch.delenv("MCTRACKER_LEGACY_HOME", raising=False)
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    assert paths.legacy_lock_file() != paths.lock_file()
    assert paths.legacy_db_file() != paths.db_file()
    assert not migration.legacy_running()              # le verrou de la v0.1 n'existe pas


def test_legacy_running_detects_held_lock_without_creating_files(tmp_path):
    lock = tmp_path / "tracker.lock"
    assert not migration.legacy_running(lock)
    assert not lock.exists()                           # test en lecture seule : rien créé
    holder = SingleInstance(lock)
    holder.acquire()
    try:
        assert migration.legacy_running(lock)
    finally:
        holder.release()
    assert not migration.legacy_running(lock)


def test_migrate_copies_everything_and_leaves_v01_untouched(homes):
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    before = (old / "mctracker.sqlite3").read_bytes()
    st = migration.status()
    assert st.available and st.sessions == 3 and st.can_run and not st.running
    assert migration.migrate() == {"sessions": 3, "segments": 6}
    assert (old / "mctracker.sqlite3").read_bytes() == before     # v0.1 intacte, octet pour octet
    s = Store(paths.db_file(), readonly=True)
    rows = s.db.execute("SELECT instance, game_dir FROM sessions ORDER BY id").fetchall()
    assert rows == [("Inst0", "C:\\g0"), ("Inst1", "C:\\g1"), ("Inst2", "C:\\g2")]
    assert s.db.execute("SELECT COUNT(*) FROM segments WHERE server='2b2t.org'").fetchone()[0] == 3
    s.close()
    assert migration.status().done


def test_second_migration_refused(homes):
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    migration.migrate()
    with pytest.raises(migration.MigrationError) as e:
        migration.migrate()
    assert e.value.code == "already_done"


def test_refused_when_target_has_sessions_and_nothing_changes(homes):
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    fake_v01_db(paths.db_file(), sessions=1)
    with pytest.raises(migration.MigrationError) as e:
        migration.migrate()
    assert e.value.code == "target_not_empty"
    s = Store(paths.db_file(), readonly=True)
    assert s.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    s.close()
    assert not migration.marker_file().exists()


def test_refused_while_v01_runs(homes):
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    holder = SingleInstance(old / "tracker.lock")
    holder.acquire()
    try:
        assert migration.status().running and not migration.status().can_run
        with pytest.raises(migration.MigrationError) as e:
            migration.migrate()
        assert e.value.code == "v01_running"
    finally:
        holder.release()
    assert not paths.db_file().exists()                # rien n'a été créé


def test_no_source(homes):
    assert not migration.status().available
    with pytest.raises(migration.MigrationError) as e:
        migration.migrate()
    assert e.value.code == "no_source"


def test_works_while_target_is_open_by_the_tracker(homes):
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    live = Store(paths.db_file())                      # le suivi tient la base ouverte
    try:
        migration.migrate()
        assert live.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 3
    finally:
        live.close()


def test_import_files_are_carried_so_auto_import_stays_consistent(homes):
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    s = Store(old / "mctracker.sqlite3")
    s.db.execute("INSERT INTO import_files (dir_key, name, size, mtime, status, seen_at) "
                 "VALUES ('c:\\g', 'a.log.gz', 1, 1, 'imported', 1)")
    s.close()
    migration.migrate()
    c = Store(paths.db_file(), readonly=True)
    n_old = sqlite3.connect(str(old / "mctracker.sqlite3")).execute("SELECT COUNT(*) FROM import_files").fetchone()[0]
    assert n_old == 1
    assert c.db.execute("SELECT COUNT(*) FROM import_files").fetchone()[0] == 1
    assert c.db.execute("SELECT 1 FROM import_files LIMIT 1").fetchone()   # import auto actif
    c.close()


def test_appcore_refuses_to_track_while_v01_runs(homes, tmp_path):
    events = []
    snaps = []
    core = AppCore(Settings(tmp_path / "s.json"), cfg=None, legacy_check=lambda: True,
                   on_event=events.append, on_snapshot=snaps.append,
                   scanner_factory=lambda cfg: type("S", (), {"scan": lambda self: [], "identifying": 0})(),
                   store_factory=lambda: Store(":memory:"))
    core.cfg["tracker"]["poll_interval"] = 0.05
    core.start()
    import time
    deadline = time.time() + 5
    while time.time() < deadline and not events:
        time.sleep(0.02)
    try:
        assert any(e.kind == V01_RUNNING for e in events)
        assert core.tracker is None                    # aucun suivi démarré
        assert any(s.state == ERROR and "v0.1" in (s.error or "") for s in snaps)
        assert core.settings.get("tracking_enabled") is True   # réglage de l'utilisateur inchangé
    finally:
        core.stop()


def test_window_api_migration_roundtrip(homes, tmp_path):
    from mctracker.api import WindowApi
    new, old = homes
    fake_v01_db(old / "mctracker.sqlite3")
    core = AppCore(Settings(tmp_path / "s.json"), cfg=None, legacy_check=lambda: False)
    api = WindowApi(core)
    st = api.migration_status()
    assert st["available"] and st["can_run"] and st["sessions"] == 3
    assert api.migration_run() == {"sessions": 3}
    assert api.migration_run() == {"code": "already_done"}
    assert api.migration_status()["done"]
