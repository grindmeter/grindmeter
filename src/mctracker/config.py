"""Chargement de la config TOML : valeurs par défaut du paquet + fichier utilisateur."""
from __future__ import annotations

import tomllib
from importlib import resources
from pathlib import Path
from typing import Any

from . import paths, settings as settings_mod


def default_config_text() -> str:
    return resources.files("mctracker").joinpath("default_config.toml").read_text(encoding="utf-8")


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Fusion récursive des tables ; les listes et scalaires de l'utilisateur remplacent."""
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load(path: Path | None = None, *, create: bool = False,
         settings: "settings_mod.Settings | None" = None) -> dict[str, Any]:
    """Dict de config.

    Sans `path` : défauts du paquet + réglages de l'appli (`settings.json`, migré depuis
    `config.toml` au premier chargement). Avec `path` : défauts + ce fichier TOML seul (dev,
    tests) ; `create=True` l'écrit s'il n'existe pas.
    """
    defaults = tomllib.loads(default_config_text())
    if path is None:
        return _merge(defaults, (settings or settings_mod.Settings()).overlay())
    if not path.exists():
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(default_config_text(), encoding="utf-8")
        return defaults
    with path.open("rb") as fh:
        user = tomllib.load(fh)
    return _merge(defaults, user)


