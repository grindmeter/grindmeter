import dataclasses
import time

from mctracker import config, paths
from mctracker.api import WindowApi
from mctracker.appcore import (GAME_UNKNOWN_INSTANCE, PROMPT_PAUSED, PROMPT_UNKNOWN, AppCore)
from mctracker.settings import Settings
from mctracker.store import Store

from test_appcore import FakeScanner, live, wait_for  # noqa: F401
import pytest


def offer(api, path):
    """Identifiant opaque d'un dossier, comme s'il venait du sélecteur ou des suggestions (côté Python)."""
    return api._offer(str(path))["id"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    st = Settings(tmp_path / "settings.json")
    cfg = config.load(settings=st)
    cfg["tracker"]["poll_interval"] = 0.02
    cfg["import"]["auto"] = False
    scanner, events = FakeScanner(), []
    core = AppCore(st, cfg=cfg, scanner_factory=lambda c: scanner,
                   store_factory=lambda: Store(paths.db_file()), on_event=events.append)
    core.scanner, core.events = scanner, events
    yield core
    core.stop()


def test_state_and_pause_prompt(env):
    api = WindowApi(env)
    env.set_tracking(False)
    env.start()
    env.scanner.procs = [live()]
    assert wait_for(lambda: env.prompts())
    st = api.get_state()
    assert st["tracking"] is False and st["prompts"][0]["kind"] == PROMPT_PAUSED
    st = api.set_tracking(True)
    assert st["tracking"] is True and not st["prompts"]


def test_unknown_instance_prompt_and_add_folder(env, tmp_path):
    api = WindowApi(env)
    env.scanner.procs = [dataclasses.replace(live(), game_dir=None, instance_name="Instance inconnue")]
    env.start()
    assert wait_for(lambda: any(e.kind == GAME_UNKNOWN_INSTANCE for e in env.events))
    assert env.prompts()[0]["kind"] == PROMPT_UNKNOWN
    assert api.add_instance(offer(api, tmp_path / "nope"))["code"] == "not_a_folder"
    inst = tmp_path / "inst"
    assert api.add_instance(offer(api, inst)).get("code") == "not_a_folder"
    inst.mkdir()
    assert api.add_instance(offer(api, inst))["code"] == "not_an_instance"
    (inst / "logs").mkdir()
    assert api.add_instance(str(inst))["code"] == "unknown_choice"   # un chemin venu de la page : refusé
    assert api.add_instance(offer(api, inst)) == {"path": str(inst)}
    assert env.settings.get("instances") == [{"path": str(inst)}]
    assert api.add_instance(offer(api, inst))["path"]          # sans doublon
    assert len(env.settings.get("instances")) == 1


def test_api_strings_and_about(env):
    api = WindowApi(env)
    assert "ui.home.on" in api.strings()["t"]
    assert api.about()["name"]
    assert api.dashboard({})["error"]                  # pas encore de base : erreur, pas d'exception


def test_tracker_reidentifies_running_game(env, tmp_path):
    unknown = dataclasses.replace(live(), game_dir=None, instance_name="Instance inconnue")
    env.scanner.procs = [unknown]
    env.start()
    assert wait_for(lambda: env.snap.games and env.snap.games[0].instance == "Instance inconnue")
    env.scanner.procs = [dataclasses.replace(unknown, game_dir=str(tmp_path), instance_name="Survie")]
    assert wait_for(lambda: env.snap.games and env.snap.games[0].instance == "Survie")


def test_suggest_folders_and_lunar_name(env, tmp_path, monkeypatch):
    from mctracker import api_roots, discovery
    since = time.time() - 30
    good = tmp_path / "profiles" / "1.20"
    (good / "logs").mkdir(parents=True)
    (good / "logs" / "latest.log").write_text("x")
    old = tmp_path / "profiles" / "1.8"
    (old / "logs").mkdir(parents=True)
    (old / "logs" / "latest.log").write_text("x")
    import os
    os.utime(old / "logs" / "latest.log", (since - 3600, since - 3600))
    assert discovery.recent_log_dirs([str(tmp_path / "profiles")], since) == [str(good)]
    inst = discovery.InstanceResolver({}).identify(r"C:\Users\x\.lunarclient\profiles\1.20")
    assert (inst.name, inst.launcher) == ("Lunar Client 1.20", "lunar")
    monkeypatch.setattr(api_roots, "SUGGEST_ROOTS", [str(tmp_path / "profiles")])
    env.scanner.procs = [dataclasses.replace(live(), game_dir=None, instance_name="Instance inconnue")]
    env.start()
    assert wait_for(lambda: env.prompts())
    got = WindowApi(env).suggest_folders(env.prompts()[0]["pid"])
    assert [g["path"] for g in got] == [str(good)] and got[0]["id"] and got[0]["id"] != str(good)


def test_settings_api(env):
    api = WindowApi(env)
    s = api.get_settings()
    assert s["language"] == "auto" and s["include_afk"] is False
    assert api.set_setting("include_afk", True)["settings"]["include_afk"] is True
    assert env.settings.get("include_afk") is True
    assert api.set_setting("language", "en")["settings"]["language"] == "en"
    assert "error" in api.set_setting("language", "xx")
    assert "error" in api.set_setting("tracking_enabled", False)      # pas exposé ici
    assert "error" in api.set_setting("instances", [])


def test_aliases_api(env):
    api = WindowApi(env)
    api.set_alias("servers", "2b2t.org", "2b2t")
    api.set_alias("servers", "2B2T.org", "Anarchie")                    # même clé, casse ignorée
    assert api.get_settings()["aliases"]["servers"] == {"2B2T.org": "Anarchie"}
    assert "error" in api.set_alias("servers", "x", " ")
    assert "error" in api.set_alias("bogus", "x", "y")
    api.remove_alias("servers", "2b2t.org")
    assert api.get_settings()["aliases"]["servers"] == {}


def test_remove_instance(env, tmp_path):
    api = WindowApi(env)
    d = tmp_path / "inst"
    (d / "logs").mkdir(parents=True)
    api.add_instance(offer(api, d))
    listed = api.get_settings()["instances"]
    assert len(listed) == 1 and listed[0]["path"] == str(d)
    assert api.remove_instance(str(d))["settings"]["instances"]       # un chemin ne désigne rien
    assert api.remove_instance(listed[0]["id"])["settings"]["instances"] == []


def test_afk_minutes(env):
    api = WindowApi(env)
    assert api.get_settings()["afk_minutes"] == 5
    assert api.set_setting("afk_minutes", 10)["settings"]["afk_minutes"] == 10
    assert "error" in api.set_setting("afk_minutes", 7)
    tr = env.settings.overlay()["tracker"]
    assert tr["afk_threshold_minutes"] == tr["afk_unfocused_minutes"] == 10
