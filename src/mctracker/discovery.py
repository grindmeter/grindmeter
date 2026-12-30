"""Découverte des dossiers d'instances et identification (launcher + nom) d'un gameDir."""
from __future__ import annotations

import glob
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("mctracker.discovery")

_MARKERS = ("logs", "saves", "mods", "options.txt")

# Nom de l'exe parent -> launcher (repli quand le chemin ne suffit pas)
PARENT_LAUNCHERS = {
    "modrinth app.exe": "modrinth",
    "modrinth-app.exe": "modrinth",
    "prismlauncher.exe": "prism",
    "polymc.exe": "polymc",
    "multimc.exe": "multimc",
    "curseforge.exe": "curseforge",
    "overwolf.exe": "curseforge",
    "minecraft.exe": "official",
    "minecraftlauncher.exe": "official",
    "gdlauncher.exe": "gdlauncher",
    "lunar client.exe": "lunar",
}


@dataclass(frozen=True)
class Instance:
    key: str           # chemin normalisé (clé de comparaison)
    game_dir: str      # chemin tel quel (affichage, accès aux fichiers)
    name: str
    launcher: str


def norm(path: str | os.PathLike[str]) -> str:
    """Clé de comparaison de chemins : séparateurs uniformes, sans slash final, minuscules (Windows)."""
    s = str(path).replace("/", "\\").rstrip("\\")
    return s.lower()


def _parts(path: str) -> list[str]:
    return [p for p in re.split(r"[\\/]+", path) if p]


def expand(pattern: str) -> str:
    return os.path.expandvars(os.path.expanduser(pattern))


def _read_instance_cfg_name(game_dir: Path) -> str | None:
    """Prism/MultiMC : instances/<dir>/instance.cfg contient name=…"""
    cfg = game_dir.parent / "instance.cfg"
    try:
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("name="):
                return line[5:].strip() or None
    except OSError:
        pass
    return None


class InstanceResolver:
    """Associe un gameDir (+ id de version) à un nom d'instance et un launcher."""

    def __init__(self, cfg: dict[str, Any], official_dir: str | None = None):
        self.cfg = cfg
        self.official_dir = official_dir or expand("%APPDATA%/.minecraft")
        self.manual = {
            norm(expand(i["path"])): i for i in cfg.get("instances", []) if i.get("path")
        }
        self._profiles_cache: tuple[float, list[dict[str, Any]]] | None = None

    # --- launcher_profiles.json (on n'y lit que name / gameDir / lastVersionId / lastUsed) ---
    def official_profiles(self) -> list[dict[str, Any]]:
        path = Path(self.official_dir) / "launcher_profiles.json"
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return []
        if self._profiles_cache and self._profiles_cache[0] == mtime:
            return self._profiles_cache[1]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("launcher_profiles.json illisible: %s", exc)
            return []
        profiles = []
        for p in (data.get("profiles") or {}).values():
            profiles.append({
                "name": p.get("name") or "",
                "type": p.get("type") or "",
                "gameDir": p.get("gameDir"),
                "lastVersionId": p.get("lastVersionId"),
                "lastUsed": p.get("lastUsed") or "",
            })
        self._profiles_cache = (mtime, profiles)
        return profiles

    def identify(self, game_dir: str | None, version_id: str | None = None,
                 parent_exe: str | None = None) -> Instance:
        game_dir = game_dir or self.official_dir
        key = norm(game_dir)
        parts = _parts(game_dir)
        low = [p.lower() for p in parts]

        def inst(name: str, launcher: str) -> Instance:
            return Instance(key, game_dir, name, launcher)

        def after(marker: str) -> str | None:
            for i, p in enumerate(low[:-1]):
                if p == marker:
                    return parts[i + 1]
            return None

        if key in self.manual:
            m = self.manual[key]
            return inst(m.get("name") or parts[-1], m.get("launcher", "manual"))

        if "modrinthapp" in low and (name := after("profiles")):
            return inst(name, "modrinth")
        if "curseforge" in low and (name := after("instances")):
            return inst(name, "curseforge")
        for launcher in ("prismlauncher", "polymc", "multimc"):
            if launcher in low and (folder := after("instances")):
                name = _read_instance_cfg_name(Path(game_dir)) or folder
                return inst(name, launcher.replace("launcher", "") or launcher)
        if "atlauncher" in low and (name := after("instances")):
            return inst(name, "atlauncher")
        if any(p.startswith("gdlauncher") for p in low) and (name := after("instances")):
            return inst(name, "gdlauncher")
        if ".lunarclient" in low:
            version = after("profiles")      # profiles/<version MC>/ = dossier de jeu de Lunar
            return inst(f"Lunar Client {version}" if version else "Lunar Client", "lunar")

        # Launcher officiel : gameDir personnalisé d'un profil, ou .minecraft partagé.
        profiles = self.official_profiles()
        for p in profiles:
            if p["gameDir"] and norm(p["gameDir"]) == key:
                return inst(p["name"] or parts[-1], "official")
        if key == norm(self.official_dir):
            candidates = [p for p in profiles if not p["gameDir"] and p["lastVersionId"] == version_id]
            candidates.sort(key=lambda p: p["lastUsed"], reverse=True)
            if candidates and candidates[0]["name"]:
                return inst(candidates[0]["name"], "official")
            launcher = PARENT_LAUNCHERS.get((parent_exe or "").lower(), "official")
            return inst(version_id or "Minecraft", launcher)

        # Inconnu : nom du dossier (ou du parent si c'est un ".minecraft"/"minecraft").
        name = parts[-1] if parts else "?"
        if name.lower() in (".minecraft", "minecraft", "instance") and len(parts) > 1:
            name = parts[-2]
        launcher = PARENT_LAUNCHERS.get((parent_exe or "").lower(), "unknown")
        return inst(name, launcher)


    def identify_logged(self, game_dir: str, mc: str | None, loader: str | None,
                        loader_version: str | None) -> Instance:
        """Comme `identify`, pour un ancien log : l'id de version (`--version`) n'est pas
        connu, on le déduit de la ligne de lancement (`Loading Minecraft 1.21.10 with Fabric
        Loader 0.18.4`) pour retrouver le profil du launcher officiel."""
        if norm(game_dir) != norm(self.official_dir) or norm(game_dir) in self.manual:
            return self.identify(game_dir)
        loader = (loader or "").lower() or None
        if loader in ("fabric", "quilt") and mc and loader_version:
            vid = f"{loader}-loader-{loader_version}-{mc}"
            prefix, suffix = f"{loader}-loader-", f"-{mc}"
        elif loader == "optifine":
            vid, prefix, suffix = "OptiFine", None, None
        else:
            vid, prefix, suffix = mc, None, None

        def fits(p: dict[str, Any]) -> bool:
            v = (p["lastVersionId"] or "")
            if loader == "optifine":
                return "optifine" in v.lower()
            if prefix and suffix:
                return v == vid or (v.startswith(prefix) and v.endswith(suffix))
            return bool(vid) and v == vid

        candidates = [p for p in self.official_profiles() if not p["gameDir"] and p["name"] and fits(p)]
        # profil à la version exacte d'abord, puis le plus récemment utilisé
        candidates.sort(key=lambda p: (p["lastVersionId"] == vid, p["lastUsed"]), reverse=True)
        name = candidates[0]["name"] if candidates else (vid or "Minecraft")
        return Instance(norm(game_dir), game_dir, name, "official")


def _glob(pattern: str) -> list[Path]:
    expanded = expand(pattern)
    if "%" in expanded:  # variable d'environnement absente
        return []
    return [Path(p) for p in sorted(glob.glob(expanded))]


def _looks_like_instance(path: Path) -> bool:
    try:
        return path.is_dir() and any((path / m).exists() for m in _MARKERS)
    except OSError:
        return False


def _all_globs(configured: list[str]) -> list[str]:
    """Globs de la config + ceux du paquet : une config migrée ou personnalisée ne doit pas
    figer la liste (les emplacements ajoutés dans une nouvelle version, comme Lunar, restent vus)."""
    import tomllib

    from .config import default_config_text
    defaults = tomllib.loads(default_config_text()).get("discovery", {}).get("globs", [])
    return list(configured) + [g for g in defaults if g not in configured]


def recent_log_dirs(roots: list[str], since: float, *, depth: int = 3) -> list[str]:
    """Dossiers (sous `roots`, `depth` niveaux) dont `logs/latest.log` a été modifié depuis `since`,
    le plus récent d'abord : candidats pour « le dossier de l'instance du jeu qui tourne »."""
    found: dict[str, float] = {}

    def walk(path: Path, level: int) -> None:
        try:
            m = (path / "logs" / "latest.log").stat().st_mtime
            if m >= since:
                found[str(path)] = m
        except OSError:
            pass
        if level >= depth:
            return
        try:
            with os.scandir(path) as it:
                subs = [Path(e.path) for e in it if e.is_dir(follow_symlinks=False)]
        except OSError:
            return
        for sub in subs:
            if sub.name.lower() not in ("logs", "mods", "saves", "resourcepacks", "config", "crash-reports", "assets", "versions",
                                      "libraries", "runtime", "cache", "shaderpacks"):
                walk(sub, level + 1)

    for root in roots:
        p = Path(expand(root))
        if p.is_dir():
            walk(p, 0)
    return [k for k, _ in sorted(found.items(), key=lambda kv: -kv[1])]


def discover(cfg: dict[str, Any], resolver: InstanceResolver) -> list[Instance]:
    """Liste des instances installées (auto + manuelles), sans doublon."""
    found: dict[str, Instance] = {}
    disc = cfg.get("discovery", {})
    candidates: list[Path] = []
    if disc.get("auto", True):
        for pattern in _all_globs(disc.get("globs", [])):
            candidates.extend(_glob(pattern))
        for p in resolver.official_profiles():
            if p["gameDir"]:
                candidates.append(Path(p["gameDir"]))
    for entry in cfg.get("instances", []):
        if entry.get("path"):
            candidates.append(Path(expand(entry["path"])))
    for path in candidates:
        if norm(path) in found or not _looks_like_instance(path):
            continue
        inst = resolver.identify(str(path))
        if inst.key == norm(resolver.official_dir):
            inst = Instance(inst.key, inst.game_dir, ".minecraft (partagé)", "official")
        found[inst.key] = inst
    return list(found.values())
