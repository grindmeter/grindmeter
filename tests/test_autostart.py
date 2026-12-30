
import pytest

from mctracker import autostart, config, settings


class FakeRegistry:
    def __init__(self):
        self.values: dict[tuple[str, str], object] = {}

    def get(self, key, name):
        return self.values.get((key, name))

    def set(self, key, name, value):
        self.values[(key, name)] = value

    def delete(self, key, name):
        self.values.pop((key, name), None)


CMD = r'"C:\venv\Scripts\pythonw.exe" -m mctracker tray --at-login'


@pytest.fixture
def reg():
    return FakeRegistry()


def test_command_prefers_pythonw_of_same_venv(tmp_path):
    (tmp_path / "python.exe").write_text("")
    (tmp_path / "pythonw.exe").write_text("")
    cmd = autostart.command(tmp_path / "python.exe")
    assert cmd == f'"{tmp_path / "pythonw.exe"}" -m mctracker tray --at-login'


def test_command_falls_back_to_interpreter(tmp_path):
    exe = tmp_path / "python3"
    assert autostart.command(exe).startswith(f'"{exe}"')


def test_sync(reg):
    assert autostart.sync(True, reg, CMD) == "activé"
    assert autostart.registered(reg) == CMD
    assert autostart.sync(True, reg, CMD) == "inchangé"
    assert autostart.sync(True, reg, CMD.replace("venv", "venv2")) == "mis à jour"
    assert autostart.sync(False, reg) == "désactivé"
    assert autostart.registered(reg) is None
    assert autostart.sync(False, reg) == "inchangé"


def test_disabled_in_task_manager(reg):
    assert not autostart.disabled_in_task_manager(reg)
    reg.set(autostart.APPROVED_KEY, autostart.VALUE_NAME, bytes([2] + [0] * 11))
    assert not autostart.disabled_in_task_manager(reg)
    reg.set(autostart.APPROVED_KEY, autostart.VALUE_NAME, bytes([3] + [0] * 11))
    assert autostart.disabled_in_task_manager(reg)


def test_default_is_enabled(cfg):
    assert autostart.configured(cfg) is True
    assert autostart.configured({}) is True


def test_apply_writes_settings_and_registry(tmp_path, reg):
    st = settings.Settings(tmp_path / "settings.json")
    autostart.apply(False, reg, cmd=CMD, settings=st)
    assert autostart.registered(reg) is None
    assert not autostart.configured(config.load(settings=st))
    autostart.apply(True, reg, cmd=CMD, settings=st)
    assert autostart.registered(reg) == CMD
    assert autostart.configured(config.load(settings=st))
    assert settings.Settings(tmp_path / "settings.json").get("autostart") is True


def test_default_registry_refuses_from_sources(monkeypatch):
    """La v2 lancée depuis les sources ne touche jamais au registre (clé Run de la v0.1)."""
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    monkeypatch.delattr(autostart.sys, "frozen", raising=False)
    monkeypatch.delenv(autostart.ALLOW_SOURCES_ENV, raising=False)
    with pytest.raises(RuntimeError, match="sources"):
        autostart.default_registry()
