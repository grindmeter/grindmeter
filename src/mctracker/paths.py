"""Emplacements des fichiers du tracker (config, base, logs)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import brand


def _base(env_var: str, fallback: Path) -> Path:
    value = os.environ.get(env_var)
    return Path(value) if value else fallback


def _dir(root: str, fallback: Path, linux: Path, name: str) -> Path:
    if home := os.environ.get("MCTRACKER_HOME"):
        return Path(home)
    if sys.platform == "win32":
        return _base(root, fallback) / name
    return linux / name


def config_dir() -> Path:
    """%APPDATA%\\<brand.DIR_NAME> (ou $MCTRACKER_HOME pour les tests)."""
    return _dir("APPDATA", Path.home() / "AppData" / "Roaming", Path.home() / ".config", brand.DIR_NAME)


def data_dir() -> Path:
    """%LOCALAPPDATA%\\<brand.DIR_NAME> : base SQLite et logs internes."""
    return _dir("LOCALAPPDATA", Path.home() / "AppData" / "Local",
                Path.home() / ".local" / "share", brand.DIR_NAME)


def settings_file() -> Path:
    """Réglages de l'appli (JSON, écrits par l'appli elle-même)."""
    return config_dir() / "settings.json"


def config_file() -> Path:
    """config.toml : réglages avancés (dev) ; source de la migration vers settings.json."""
    return config_dir() / "config.toml"


def legacy_config_file() -> Path:
    """config.toml de la v0.1 (lecture seule : migration). Sous MCTRACKER_HOME = config_file()."""
    return _legacy_dir("APPDATA", Path.home() / "AppData" / "Roaming", Path.home() / ".config") / "config.toml"


def _legacy_data_dir() -> Path:
    """Dossier de données v0.1. Sous MCTRACKER_HOME, jamais le même que celui de Grindmeter (sinon
    « la v0.1 tourne » verrait notre propre verrou) : `MCTRACKER_LEGACY_HOME`, sinon `<home>/v01`."""
    if legacy := os.environ.get("MCTRACKER_LEGACY_HOME"):
        return Path(legacy)
    if home := os.environ.get("MCTRACKER_HOME"):
        return Path(home) / "v01"
    return _legacy_dir("LOCALAPPDATA", Path.home() / "AppData" / "Local", Path.home() / ".local" / "share")


def legacy_lock_file() -> Path:
    """Verrou du tracker v0.1 : s'il est pris, la v0.1 tourne."""
    return _legacy_data_dir() / "tracker.lock"


def legacy_db_file() -> Path:
    return _legacy_data_dir() / "mctracker.sqlite3"


def _legacy_dir(root: str, fallback: Path, linux: Path) -> Path:
    return _dir(root, fallback, linux, brand.LEGACY_DIR_NAME)


def webview_dir() -> Path:
    """Dossier de données de WebView2 (profil du navigateur intégré) : %LOCALAPPDATA%\\Grindmeter\\webview.
    **Sous-dossier réservé** : pywebview (mode privé) le SUPPRIME en entier à la fermeture de la fenêtre ;
    l'installeur le supprime aussi à la désinstallation. Ne jamais y ranger autre chose."""
    return data_dir() / "webview"


def log_file() -> Path:
    return data_dir() / "logs" / "tracker.log"


def db_file() -> Path:
    return data_dir() / "mctracker.sqlite3"


def lock_file() -> Path:
    return data_dir() / "tracker.lock"


def backup_dir() -> Path:
    return data_dir() / "backups"
