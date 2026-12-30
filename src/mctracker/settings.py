"""Réglages de l'appli : `settings.json` (écrit par l'appli, pas édité à la main).

- Valeurs invalides ou de mauvais type : retour au défaut (loguées), jamais d'exception.
- JSON illisible : renommé en `.corrupt`, défauts utilisés.
- Écriture atomique ; les clés inconnues sont conservées (version plus récente de l'appli).
- `to_cfg()` produit le dict de config attendu par le reste du code (défauts du paquet
  `default_config.toml` + réglages) : `config.load()` s'en sert.
- Migration : au premier chargement sans settings.json, un `config.toml` existant (v0.1 ou dev)
  est converti (jamais modifié). Dans `advanced` : seulement les valeurs
  différentes des défauts de la v0.1 (legacy_v01_defaults.toml), sans les clés obsolètes.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import tomllib
from importlib import resources
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger("mctracker.settings")

SCHEMA = 1
LANGUAGES = ("auto", "fr", "en")
TIME_FORMATS = ("hours", "days")
AFK_CHOICES = (2, 5, 10, 15)      # minutes ; sert au seuil d'inactivité ET de fenêtre en arrière-plan

DEFAULTS: dict[str, Any] = {
    "schema": SCHEMA,
    "language": "auto",            # auto = langue de Windows (fr si français, sinon en)
    "tracking_enabled": True,      # « Off reste Off » : mémorisé d'un lancement à l'autre
    "autostart": True,
    "include_afk": False,
    "afk_minutes": 5,
    "time_format": "hours",        # hours : 319 h 05 ; days : 13 j 7 h 5 min
    "import_auto": True,
    "first_run_done": False,
    "instances": [],               # ajouts manuels : [{"path", "name"?, "launcher"?}]
    "aliases": {"servers": {}, "worlds": {}},
    "server_colors": [],
    "license": None,               # jeton de licence (hors ligne), voir licensing.py
    "advanced": {},                # surcharge du dict de config (réglages techniques, dev)
}

# (clé de réglage) -> (section, clé) du dict de config historique
CFG_MAP = {
    "autostart": ("tracker", "autostart"),
    "include_afk": ("stats", "include_afk"),
    "import_auto": ("import", "auto"),
    "server_colors": ("dashboard", "server_colors"),
}


def _is_str_dict(v: Any) -> bool:
    return isinstance(v, dict) and all(isinstance(k, str) and isinstance(x, str) for k, x in v.items())


def _valid(key: str, v: Any) -> bool:
    if key in ("tracking_enabled", "autostart", "include_afk", "import_auto", "first_run_done"):
        return isinstance(v, bool)
    if key == "language":
        return v in LANGUAGES
    if key == "time_format":
        return v in TIME_FORMATS
    if key == "afk_minutes":
        return v in AFK_CHOICES and not isinstance(v, bool)
    if key == "schema":
        return isinstance(v, int) and not isinstance(v, bool)
    if key == "instances":
        return isinstance(v, list) and all(isinstance(i, dict) and isinstance(i.get("path"), str)
                                           and i["path"] for i in v)
    if key == "aliases":
        return isinstance(v, dict) and all(_is_str_dict(v.get(k, {})) for k in ("servers", "worlds"))
    if key == "server_colors":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if key == "license":
        return v is None or isinstance(v, str)
    if key == "advanced":
        return isinstance(v, dict)
    return True                    # clé inconnue : conservée telle quelle


def sanitize(raw: Any) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if key in DEFAULTS and not _valid(key, value):
            log.warning("Réglage %r invalide (%r) : valeur par défaut", key, value)
        elif key == "aliases":
            out[key] = {"servers": dict(value.get("servers", {})), "worlds": dict(value.get("worlds", {}))}
        else:
            out[key] = copy.deepcopy(value)
    return out


# --- migration config.toml -> settings ------------------------------------------------------

# Clés de la v0.1 qui n'existent plus en v2 (détection par ligne de commande, serveur HTTP).
OBSOLETE = (("detection", "main_classes"), ("detection", "fallback"),
            ("dashboard", "host"), ("dashboard", "port"))


def _legacy_defaults() -> dict[str, Any]:
    text = resources.files("mctracker").joinpath("legacy_v01_defaults.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


def _prune(data: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """Ne garde que ce qui diffère des défauts : une valeur identique n'est pas un choix."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        ref = defaults.get(key)
        if isinstance(value, dict) and isinstance(ref, dict):
            if sub := _prune(value, ref):
                out[key] = sub
        elif key not in defaults or value != ref:
            out[key] = value
    return out


def from_toml(data: dict[str, Any]) -> dict[str, Any]:
    """Convertit un config.toml en réglages ; ce qui n'a pas de réglage va dans `advanced`."""
    data = copy.deepcopy(data)
    raw: dict[str, Any] = {}
    for key, (section, name) in CFG_MAP.items():
        table = data.get(section)
        if isinstance(table, dict) and name in table:
            raw[key] = table.pop(name)
            if not table:
                del data[section]
    tracker = data.get("tracker")
    if isinstance(tracker, dict):
        if tracker.get("afk_threshold_minutes") in AFK_CHOICES:
            raw["afk_minutes"] = tracker["afk_threshold_minutes"]
        tracker.pop("afk_threshold_minutes", None)
        tracker.pop("afk_unfocused_minutes", None)
    if isinstance(data.get("aliases"), dict):
        aliases = data.pop("aliases")
        raw["aliases"] = {"servers": aliases.get("servers", {}), "worlds": aliases.get("worlds", {})}
    if "instances" in data:
        raw["instances"] = data.pop("instances")
    for section, name in OBSOLETE:
        if isinstance(data.get(section), dict):
            data[section].pop(name, None)
    # `advanced` = seulement les valeurs que l'utilisateur a changées par rapport aux défauts de
    # la v0.1 : copier les défauts figerait les regex, launchers, etc. et bloquerait leurs améliorations
    raw["advanced"] = _prune(data, _legacy_defaults())
    # chaque valeur passe par sanitize : une valeur invalide du TOML retombe sur le défaut
    return {k: v for k, v in sanitize(raw).items() if k in raw}


def peek(key: str, path: Path | None = None) -> Any:
    """Lit un réglage SANS effet de bord (ni migration, ni mise en quarantaine, ni écriture) : pour un
    lancement qui va peut-être s'arrêter tout de suite (2e instance, démarrage auto désactivé).
    Fichier absent ou illisible = valeur par défaut."""
    try:
        raw = json.loads((path or paths.settings_file()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    return sanitize(raw)[key]


def migrate_candidates() -> list[Path]:
    return [paths.config_file(), paths.legacy_config_file()]


class Settings:
    def __init__(self, path: Path | None = None, *, migrate_from: list[Path] | None = None):
        self.path = path or paths.settings_file()
        self._migrate_from = migrate_from if migrate_from is not None else (
            migrate_candidates() if path is None else [])
        self._lock = threading.RLock()
        self.data: dict[str, Any] = sanitize(None)
        self.migrated_from: Path | None = None
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                self.data = self._migrate()
                return
            except (OSError, ValueError) as exc:
                log.error("settings.json illisible (%s) : défauts utilisés", exc)
                self._quarantine()
                self.data = sanitize(None)
                return
            self.data = sanitize(raw)

    def _quarantine(self) -> None:
        try:
            os.replace(self.path, self.path.with_name(self.path.name + ".corrupt"))
        except OSError:
            pass

    def _migrate(self) -> dict[str, Any]:
        for src in self._migrate_from:
            try:
                with src.open("rb") as fh:
                    old = tomllib.load(fh)
            except FileNotFoundError:
                continue
            except (OSError, tomllib.TOMLDecodeError) as exc:
                log.warning("Migration : %s illisible (%s)", src, exc)
                continue
            data = sanitize(from_toml(old))
            self.migrated_from = src
            try:
                self._write(data)
            except OSError:
                log.exception("Migration : écriture de settings.json impossible")
            log.info("Réglages migrés depuis %s", src)
            return data
        return sanitize(None)

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    # --- accès ----------------------------------------------------------------------------

    def get(self, key: str) -> Any:
        with self._lock:
            return copy.deepcopy(self.data[key])

    def update(self, **changes: Any) -> None:
        """Change des réglages et écrit le fichier. Valeur invalide : ValueError, rien d'écrit."""
        with self._lock:
            for key, value in changes.items():
                if key not in DEFAULTS:
                    raise ValueError(f"réglage inconnu : {key}")
                if not _valid(key, value):
                    raise ValueError(f"valeur invalide pour {key} : {value!r}")
            new = {**self.data, **copy.deepcopy(changes)}
            self._write(new)
            self.data = new

    def mtime(self) -> float | None:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return None

    # --- vers le dict de config historique -------------------------------------------------

    def overlay(self) -> dict[str, Any]:
        with self._lock:
            d = copy.deepcopy(self.data)
        out: dict[str, Any] = copy.deepcopy(d["advanced"])
        for key, (section, name) in CFG_MAP.items():
            out.setdefault(section, {})[name] = d[key]
        tr = out.setdefault("tracker", {})
        tr["afk_threshold_minutes"] = tr["afk_unfocused_minutes"] = d["afk_minutes"]
        out["aliases"] = d["aliases"]
        out["instances"] = d["instances"]
        return out
