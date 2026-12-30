"""Premier lancement guidé : instances, aperçu sans écriture, import réel, fin de l'assistant."""
import sqlite3

import pytest

from mctracker import config, onboarding, paths
from mctracker.api import WindowApi
from mctracker.appcore import AppCore
from mctracker.settings import Settings
from mctracker.store import Store

from test_importer import CONNECT, JOINED, LAUNCH, STOP, DAY, GameDir, L, ts


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path / "home"))
    game = GameDir(tmp_path)
    game.gz("2026-09-17-1.log.gz", [L("10:00:00", LAUNCH), L("10:01:00", CONNECT), L("10:01:01", JOINED),
                                    L("10:30:00", STOP)], ts(DAY, "11:00:00"))
    st = Settings(tmp_path / "home" / "settings.json")
    cfg = config.load(settings=st)
    cfg["instances"] = [{"path": str(game.path), "name": "Test", "launcher": "manual"}]
    cfg["import"]["auto"] = False
    core = AppCore(st, cfg=cfg, scanner_factory=lambda c: None)
    return core, WindowApi(core)


def sessions():
    db = sqlite3.connect(paths.db_file())
    return db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]


def test_instances_found(env):
    core, api = env
    names = [i["name"] for i in api.onboarding_instances()]
    assert "Test" in names


def test_preview_writes_nothing(env):
    core, api = env
    p = api.onboarding_preview()
    assert p["sessions"] == 1 and p["play"] > 25 * 60 and p["instances"][0]["name"] == "Test"
    assert sessions() == 0
    assert not (paths.data_dir() / "backups").exists()


def test_import_then_nothing_left(env):
    core, api = env
    assert api.onboarding_import() == {"added": 1}
    assert sessions() == 1
    assert api.onboarding_preview()["sessions"] == 0
    assert Store(paths.db_file()).has_import_files()      # l'import auto peut s'activer


def test_finish(env):
    core, api = env
    assert api.onboarding_needed() is True
    assert "settings" in api.onboarding_finish()
    assert api.onboarding_needed() is False
    assert core.settings.get("first_run_done") is True


def test_import_from_wizard_then_stats_read_it(env):
    """Import depuis l'assistant, puis lecture par les stats (période « Tout »), même base."""
    core, api = env
    assert api.onboarding_import() == {"added": 1}
    d = api.dashboard({"days": ""})
    assert "error" not in d
    assert d["totals"]["sessions"] == 1 and d["totals"]["play"] > 25 * 60
    assert d["range"]["first"].startswith("2026-09-17")
    assert (paths.data_dir() / "mctracker.sqlite3").exists()


def test_instances_show_last_activity_and_hide_stale_ones(tmp_path, monkeypatch):
    """Deux Lunar (« Lunar Client » = ancien offline\\multiver, rien depuis 2024 ; « Lunar Client 1.20 ») :
    chaque instance porte la date de son log le plus récent, et `stale` (> 6 mois) la masque par défaut."""
    import os
    from types import SimpleNamespace as NS
    now = 1_800_000_000.0
    old, recent, empty = (tmp_path / n for n in ("multiver", "1.20", "jamais"))
    for d in (old, recent):
        (d / "logs").mkdir(parents=True)
        (d / "logs" / "latest.log").write_text("x")
    empty.mkdir()
    for p, t in ((old / "logs", now - 400 * 86400), (old / "logs" / "latest.log", now - 500 * 86400),
                 (recent / "logs", now - 9 * 86400), (recent / "logs" / "latest.log", now - 2 * 86400)):
        os.utime(p, (t, t))
    found = [NS(name="Lunar Client", launcher="lunar", game_dir=str(old)),
             NS(name="Lunar Client 1.20", launcher="lunar", game_dir=str(recent)),
             NS(name="Vide", launcher="modrinth", game_dir=str(empty))]
    monkeypatch.setattr(onboarding, "discover", lambda cfg, resolver: found)
    monkeypatch.setattr(onboarding, "InstanceResolver", lambda cfg: None)
    got = {i["name"]: i for i in onboarding.instances_found({}, now=now)}
    assert got["Lunar Client"]["last_active"] == now - 400 * 86400 and got["Lunar Client"]["stale"] is True
    assert got["Lunar Client 1.20"]["last_active"] == now - 2 * 86400 and got["Lunar Client 1.20"]["stale"] is False
    assert got["Vide"]["last_active"] is None and got["Vide"]["stale"] is False    # inconnu : jamais masqué
    assert onboarding.last_active(None) is None
