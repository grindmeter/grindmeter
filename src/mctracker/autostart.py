"""Démarrage auto avec Windows : valeur dans HKCU\\...\\CurrentVersion\\Run (sans admin).

Source de vérité : `[tracker] autostart` dans la config (vrai par défaut). Le registre est
aligné dessus :
- à chaque démarrage du tray (et quand la config change pendant qu'il tourne) ;
- par `mctracker autostart on|off` et par la case « Démarrer avec Windows » du menu, qui
  écrivent la config ET le registre (`apply`).

La commande enregistrée lance `pythonw.exe -m mctracker tray --at-login` (pas de console).
Avec `--at-login`, si la config dit `autostart = false`, le tray retire la valeur et s'arrête.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Protocol

from . import brand, paths, settings as settings_mod

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# « Applications de démarrage » du Gestionnaire des tâches / Paramètres : peut désactiver
# une valeur de Run sans la supprimer (1er octet impair = désactivée).
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = brand.RUN_VALUE_NAME
AT_LOGIN_FLAG = "--at-login"


class Registry(Protocol):
    def get(self, key: str, name: str) -> object | None: ...
    def set(self, key: str, name: str, value: str) -> None: ...
    def delete(self, key: str, name: str) -> None: ...


class WinRegistry:
    """HKEY_CURRENT_USER via winreg (Windows uniquement)."""

    def __init__(self) -> None:
        import winreg  # noqa: F401  (ImportError hors Windows)

    def get(self, key: str, name: str) -> object | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as h:
                return winreg.QueryValueEx(h, name)[0]
        except FileNotFoundError:
            return None

    def set(self, key: str, name: str, value: str) -> None:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as h:
            winreg.SetValueEx(h, name, 0, winreg.REG_SZ, value)

    def delete(self, key: str, name: str) -> None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as h:
                winreg.DeleteValue(h, name)
        except FileNotFoundError:
            pass


ALLOW_SOURCES_ENV = "MCTRACKER_ALLOW_REGISTRY"


def default_registry() -> Registry:
    if sys.platform != "win32":
        raise RuntimeError("le démarrage auto n'existe que sous Windows")
    if not getattr(sys, "frozen", False) and not os.environ.get(ALLOW_SOURCES_ENV):
        # lancée depuis les sources : ne jamais toucher au registre (la copie stable v0.1 y a sa clé)
        raise RuntimeError("depuis les sources, l'appli n'écrit jamais dans le registre "
                           f"({ALLOW_SOURCES_ENV}=1 pour forcer)")
    return WinRegistry()


def pythonw(executable: str | Path | None = None) -> Path:
    """pythonw.exe à côté de l'interpréteur courant (même venv), sinon l'interpréteur lui-même."""
    exe = Path(executable or sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.exists() else exe


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def launch_args(*extra: str) -> list[str]:
    """Commande pour relancer l'appli : l'exe installé (gelé), sinon pythonw -m mctracker."""
    if is_frozen():
        return [sys.executable, "tray", *extra]
    return [str(pythonw()), "-m", "mctracker", "tray", *extra]


def command(executable: str | Path | None = None) -> str:
    if executable is None and is_frozen():
        return f'"{sys.executable}" tray {AT_LOGIN_FLAG}'
    return f'"{pythonw(executable)}" -m mctracker tray {AT_LOGIN_FLAG}'


def registered(reg: Registry) -> str | None:
    value = reg.get(RUN_KEY, VALUE_NAME)
    return value if isinstance(value, str) else None


def disabled_in_task_manager(reg: Registry) -> bool:
    data = reg.get(APPROVED_KEY, VALUE_NAME)
    return isinstance(data, (bytes, bytearray)) and len(data) > 0 and bool(data[0] & 1)


def sync(enabled: bool, reg: Registry, cmd: str | None = None) -> str:
    """Aligne le registre sur `enabled`. Retourne ce qui a été fait."""
    current = registered(reg)
    if enabled:
        cmd = cmd or command()
        if current == cmd:
            return "inchangé"
        reg.set(RUN_KEY, VALUE_NAME, cmd)
        return "mis à jour" if current else "activé"
    if current is None:
        return "inchangé"
    reg.delete(RUN_KEY, VALUE_NAME)
    return "désactivé"


def configured(cfg: dict) -> bool:
    return bool(cfg.get("tracker", {}).get("autostart", True))


def apply(enabled: bool, reg: Registry, *, cmd: str | None = None,
          settings: "settings_mod.Settings | None" = None) -> str:
    """Change le réglage partout : settings.json (source de vérité) puis registre."""
    (settings or settings_mod.Settings()).update(autostart=enabled)
    return sync(enabled, reg, cmd)
