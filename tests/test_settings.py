import json

import pytest

from mctracker import config, paths, settings
from mctracker.settings import Settings


def test_defaults_without_file(tmp_path):
    st = Settings(tmp_path / "settings.json")
    assert st.get("tracking_enabled") is True and st.get("language") == "auto"
    assert not (tmp_path / "settings.json").exists()      # rien d'écrit tant que rien ne change


def test_update_persists_and_roundtrips(tmp_path):
    p = tmp_path / "settings.json"
    st = Settings(p)
    st.update(tracking_enabled=False, language="en", include_afk=True)
    again = Settings(p)
    assert again.get("tracking_enabled") is False
    assert again.get("language") == "en" and again.get("include_afk") is True
    assert not p.with_name("settings.json.tmp").exists()


def test_update_rejects_bad_values_and_unknown_keys(tmp_path):
    st = Settings(tmp_path / "settings.json")
    with pytest.raises(ValueError):
        st.update(language="klingon")
    with pytest.raises(ValueError):
        st.update(autostart="oui")
    with pytest.raises(ValueError):
        st.update(nope=1)
    assert st.get("language") == "auto"


def test_invalid_values_fall_back_unknown_keys_kept(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"autostart": "yes", "language": "fr", "futur": {"a": 1},
                             "server_colors": "2b2t.org"}), encoding="utf-8")
    st = Settings(p)
    assert st.get("autostart") is True and st.get("language") == "fr"
    assert st.get("server_colors") == []
    st.update(include_afk=True)
    assert json.loads(p.read_text(encoding="utf-8"))["futur"] == {"a": 1}


def test_corrupt_file_is_quarantined(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{pas du json", encoding="utf-8")
    st = Settings(p)
    assert st.get("tracking_enabled") is True
    assert (tmp_path / "settings.json.corrupt").exists() and not p.exists()


def test_get_returns_copy(tmp_path):
    st = Settings(tmp_path / "settings.json")
    st.get("instances").append({"path": "x"})
    assert st.get("instances") == []


def test_overlay_feeds_legacy_cfg(tmp_path):
    st = Settings(tmp_path / "settings.json")
    st.update(autostart=False, include_afk=True, import_auto=False, server_colors=["2b2t.org"],
              aliases={"servers": {"1.2.3.4": "Max"}, "worlds": {}},
              instances=[{"path": r"D:\Jeux\X", "name": "X"}])
    cfg = config.load(settings=st)
    assert cfg["tracker"]["autostart"] is False and cfg["tracker"]["poll_interval"] == 5
    assert cfg["stats"]["include_afk"] is True and cfg["import"]["auto"] is False
    assert cfg["dashboard"]["server_colors"] == ["2b2t.org"]
    assert cfg["aliases"]["servers"] == {"1.2.3.4": "Max"}
    assert cfg["instances"] == [{"path": r"D:\Jeux\X", "name": "X"}]
    assert "logs" in cfg and "events" in cfg["logs"]       # défauts du paquet conservés


def test_advanced_overrides_package_defaults(tmp_path):
    st = Settings(tmp_path / "settings.json")
    st.update(advanced={"tracker": {"poll_interval": 2}})
    cfg = config.load(settings=st)
    assert cfg["tracker"]["poll_interval"] == 2 and cfg["tracker"]["gap_factor"] == 3


# --- migration config.toml -> settings.json ---------------------------------------------------

OLD_TOML = '''
[tracker]
autostart = false
poll_interval = 2

[stats]
include_afk = true

[import]
auto = false
silence_minutes = 30

[dashboard]
port = 9000
server_colors = ["2b2t.org"]

[aliases.servers]
"1.2.3.4" = "Max"

[[instances]]
path = 'D:\\Jeux\\X'
name = "X"
'''


def test_migration_from_config_toml(tmp_path):
    old = tmp_path / "config.toml"
    old.write_text(OLD_TOML, encoding="utf-8")
    st = Settings(tmp_path / "settings.json", migrate_from=[old])
    assert st.migrated_from == old
    assert st.get("autostart") is False and st.get("include_afk") is True
    assert st.get("import_auto") is False and st.get("server_colors") == ["2b2t.org"]
    assert st.get("aliases")["servers"] == {"1.2.3.4": "Max"}
    assert st.get("instances") == [{"path": "D:\\Jeux\\X", "name": "X"}]
    # valeurs changées conservées dans `advanced` ; dashboard.port est obsolète
    assert st.get("advanced") == {"tracker": {"poll_interval": 2}, "import": {"silence_minutes": 30}}
    assert (tmp_path / "settings.json").exists()
    assert old.read_text(encoding="utf-8") == OLD_TOML        # jamais modifié
    cfg = config.load(settings=st)
    assert cfg["tracker"]["poll_interval"] == 2 and cfg["import"]["silence_minutes"] == 30


def test_migration_only_once(tmp_path):
    old = tmp_path / "config.toml"
    old.write_text(OLD_TOML, encoding="utf-8")
    Settings(tmp_path / "settings.json", migrate_from=[old]).update(autostart=True)
    old.write_text("[tracker]\nautostart = false\n", encoding="utf-8")
    again = Settings(tmp_path / "settings.json", migrate_from=[old])
    assert again.migrated_from is None and again.get("autostart") is True


def test_migration_skips_broken_toml(tmp_path):
    bad, good = tmp_path / "a.toml", tmp_path / "b.toml"
    bad.write_text("[tracker\n", encoding="utf-8")
    good.write_text("[stats]\ninclude_afk = true\n", encoding="utf-8")
    st = Settings(tmp_path / "settings.json", migrate_from=[bad, good])
    assert st.migrated_from == good and st.get("include_afk") is True


def test_migration_invalid_values_fall_back(tmp_path):
    old = tmp_path / "config.toml"
    old.write_text('[dashboard]\nserver_colors = "2b2t.org"\n', encoding="utf-8")
    assert Settings(tmp_path / "settings.json", migrate_from=[old]).get("server_colors") == []


def test_default_path_migrates_from_home_config(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[stats]\ninclude_afk = true\n", encoding="utf-8")
    assert config.load()["stats"]["include_afk"] is True
    assert paths.settings_file() == tmp_path / "settings.json" and paths.settings_file().exists()


def test_legacy_paths_distinct_from_v2(monkeypatch):
    monkeypatch.delenv("MCTRACKER_HOME", raising=False)
    monkeypatch.setattr(paths.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", r"C:\A")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\L")
    assert paths.config_dir().name == "Grindmeter"
    assert paths.legacy_config_file().parent.name == "mc-tracker"
    assert paths.legacy_lock_file().parent.name == "mc-tracker"
    assert paths.lock_file() != paths.legacy_lock_file()
    assert paths.db_file() != paths.legacy_db_file()


def test_migration_keeps_only_changes_from_v01_defaults(tmp_path):
    """Un config.toml copié des défauts v0.1 ne doit rien figer ; les clés obsolètes sautent."""
    from mctracker import settings as S
    defaults = (S.resources.files("mctracker").joinpath("legacy_v01_defaults.toml")
                .read_text(encoding="utf-8"))
    old = tmp_path / "config.toml"
    old.write_text(defaults, encoding="utf-8")
    st = Settings(tmp_path / "settings.json", migrate_from=[old])
    assert st.get("advanced") == {}
    assert config.load(settings=st)["logs"] == config.load(tmp_path / "absent.toml")["logs"]
    # l'utilisateur change une valeur, une regex et une liste : seules elles sont gardées
    old.write_text(defaults.replace("silence_minutes = 60", "silence_minutes = 30")
                   .replace("port = 8765", "port = 9000"), encoding="utf-8")
    (tmp_path / "settings.json").unlink()
    st = Settings(tmp_path / "settings.json", migrate_from=[old])
    assert st.get("advanced") == {"import": {"silence_minutes": 30}}     # dashboard.port obsolète


def test_migration_drops_obsolete_but_keeps_unknown_custom_keys(tmp_path):
    old = tmp_path / "config.toml"
    old.write_text('[detection]\n[detection.main_classes]\n"a.B" = "x"\n[detection.fallback]\n'
                   'required_args = ["--x"]\n[dashboard]\nhost = "0.0.0.0"\nserver_colors = ["a"]\n'
                   '[ma_section]\nx = 1\n', encoding="utf-8")
    st = Settings(tmp_path / "settings.json", migrate_from=[old])
    assert st.get("advanced") == {"ma_section": {"x": 1}}
    assert st.get("server_colors") == ["a"]
