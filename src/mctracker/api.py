"""API exposée à la fenêtre (pywebview `js_api`) : l'interface ne parle qu'à ça.

Pas de serveur HTTP : le JavaScript appelle ces méthodes publiques. Les attributs internes sont
préfixés `_` (pywebview expose tout ce qui est public, y compris les objets imbriqués).
Chaque méthode renvoie des types JSON simples et ne lève jamais : erreur = `{"error": ...}`.

**Aucune méthode n'accepte un chemin venant de la page** (une page compromise ne doit pas pouvoir désigner
un fichier ou un dossier) : les dossiers proposés (sélecteur, suggestions) reçoivent un identifiant opaque
côté Python (`_offer`), la page ne renvoie que cet identifiant ; un dossier d'instance enregistré est désigné
par un identifiant dérivé de son chemin ; l'export CSV demande lui-même le fichier de destination (boîte de
dialogue native) et ne reçoit de la page que les filtres de Stats.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Callable

from . import brand, features, licensing, migration, onboarding, paths
from .appcore import AppCore
from .discovery import expand
from .settings import AFK_CHOICES
from .i18n import catalog, language, t
from .web import payload as web

log = logging.getLogger("mctracker.api")

# Dossiers de launchers connus (pour « Ouvrir le dossier du launcher » : on y retrouve celui de l'instance)
LAUNCHER_DIRS = {
    "official": "%APPDATA%/.minecraft",
    "modrinth": "%APPDATA%/ModrinthApp/profiles",
    "curseforge": "%USERPROFILE%/curseforge/minecraft/Instances",
    "prism": "%APPDATA%/PrismLauncher/instances",
    "atlauncher": "%APPDATA%/ATLauncher/instances",
    "lunar": "%USERPROFILE%/.lunarclient/profiles",
}


ALIAS_MAX = 200


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]


def instance_id(path: str) -> str:
    """Identifiant stable et opaque d'un dossier d'instance enregistré (la page ne renvoie jamais de chemin)."""
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:16]


def app_version() -> str:
    from . import __version__
    return __version__


class WindowApi:
    def __init__(self, core: AppCore, *, folder_picker: Callable[[], str | None] | None = None,
                 opener: Callable[[Path], None] = open_path,
                 file_saver: Callable[[str], str | None] | None = None):
        self._core = core
        self._pick = folder_picker
        self._save = file_saver          # (nom proposé) -> chemin choisi dans la boîte native, ou None
        self._open = opener
        self._offers: dict[str, str] = {}   # identifiant opaque -> dossier proposé par Python

    def _offer(self, path: str) -> dict[str, str]:
        for oid, known in self._offers.items():
            if known == path:
                return {"id": oid, "path": path}
        if len(self._offers) > 200:
            self._offers.clear()
        oid = secrets.token_urlsafe(12)
        self._offers[oid] = path
        return {"id": oid, "path": path}

    # --- textes ----------------------------------------------------------------------------

    def strings(self) -> dict[str, Any]:
        merged = {**catalog("en"), **catalog(language())}
        return {"lang": language(), "app_name": brand.APP_NAME,
                "t": {k: v for k, v in merged.items() if k.startswith("ui.")}}

    # --- accueil ---------------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        snap = self._core.snap
        return {
            "tracking": self._core.tracking,
            "state": snap.state,
            "status": snap.status_line(),
            "today": snap.today_line(),
            "error": snap.error,
            "identifying": self._core.identifying,
            "games": [{"instance": g.instance, "label": g.label(), "afk": g.afk} for g in snap.games],
            "prompts": self._core.prompts(),
        }

    def set_tracking(self, enabled: bool) -> dict[str, Any]:
        self._core.set_tracking(bool(enabled))
        return self.get_state()

    def dismiss_prompt(self, kind: str, pid: int) -> None:
        self._core.dismiss_prompt(str(kind), int(pid))

    # --- stats -----------------------------------------------------------------------------

    def dashboard(self, query: dict[str, Any] | None = None) -> dict[str, Any]:
        import time
        try:
            cfg = self._core.cfg
            colors = cfg.get("dashboard", {}).get("server_colors", [])
            payload, _ = web.build_payload(
                lambda: web.readonly_store(paths.db_file()),
                {k: str(v) for k, v in (query or {}).items() if v is not None},
                now=time.time(), include_afk=bool(cfg.get("stats", {}).get("include_afk", False)),
                server_colors=[c for c in colors if isinstance(c, str)] if isinstance(colors, list) else [],
                aliases=self._aliases)
            payload["time_format"] = self._core.settings.get("time_format")
            return payload
        except Exception as exc:
            log.exception("Stats impossibles")
            return {"error": f"{type(exc).__name__}: {exc}"}

    def export_csv(self, query: dict[str, Any] | None = None) -> dict[str, Any]:
        """Export (gratuit) des segments de la période et des filtres de Stats. Le fichier est choisi dans la
        boîte d'enregistrement native ouverte ICI : la page ne fournit que les filtres."""
        import time
        from . import export, stats
        if self._save is None:
            return {"error": "export indisponible"}
        args = {k: str(v) for k, v in (query or {}).items()
                if k in ("days", "since", "until", "instance", "server") and v is not None}
        now = time.time()
        try:
            since, until = web.parse_range(args, now)
        except ValueError as exc:
            return {"error": f"paramètre invalide : {exc}"}
        try:
            dest = self._save(export.default_name(now))
        except Exception:
            log.exception("Boîte d'enregistrement impossible")
            return {"error": t("ui.stats.export.failed", error="dialog")}
        if not dest:
            return {"cancelled": True}
        dest_path = Path(dest)
        if dest_path.suffix.lower() != ".csv":
            dest_path = dest_path.with_name(dest_path.name + ".csv")
        try:
            with web.readonly_store(paths.db_file()) as store:
                slices = [] if store is None else stats.filter_slices(
                    stats.load(store, since, min(until or now, now), self._aliases()),
                    instance=args.get("instance") or None, server=args.get("server") or None)
                n = export.save_csv(slices, dest_path)
        except Exception as exc:
            log.exception("Export CSV impossible")
            return {"error": t("ui.stats.export.failed", error=f"{type(exc).__name__}: {exc}")}
        log.info("Export CSV : %s ligne(s) écrite(s)", n)
        return {"rows": n, "file": dest_path.name}

    def _aliases(self) -> Any:
        from . import config, stats
        return stats.aliases_from_cfg(config.load(settings=self._core.settings))

    # --- ajout d'un dossier d'instance -----------------------------------------------------

    def pick_folder(self) -> dict[str, str] | None:
        """Sélecteur de dossier natif : {id, path} (le chemin n'est renvoyé que pour l'affichage)."""
        if self._pick is None:
            return None
        try:
            path = self._pick()
        except Exception:
            log.exception("Sélecteur de dossier impossible")
            return None
        return self._offer(str(path)) if path else None

    def suggest_folders(self, pid: int | None = None) -> list[dict[str, str]]:
        try:
            return [self._offer(str(p)) for p in self._core.suggest_folders(pid)]
        except Exception:
            log.exception("Suggestions de dossiers impossibles")
            return []

    def add_instance(self, choice: str) -> dict[str, Any]:
        """`choice` = identifiant d'un dossier proposé par `pick_folder` / `suggest_folders`."""
        path = self._offers.get(choice) if isinstance(choice, str) else None
        if path is None:
            return {"error": t("ui.dialog.err.other", error="choix inconnu"), "code": "unknown_choice"}
        try:
            return {"path": self._core.add_instance(path)}
        except ValueError as exc:
            code = str(exc)
            if code in ("not_a_folder", "not_an_instance"):
                return {"error": t(f"ui.dialog.err.{code}"), "code": code}
            return {"error": t("ui.dialog.err.other", error=code), "code": "other"}
        except Exception as exc:
            log.exception("Ajout du dossier impossible")
            return {"error": t("ui.dialog.err.other", error=f"{type(exc).__name__}: {exc}"), "code": "other"}

    def launcher_folders(self) -> list[dict[str, str]]:
        out = []
        for key, pattern in LAUNCHER_DIRS.items():
            if Path(expand(pattern)).is_dir():
                out.append({"key": key, "label": t(f"ui.launcher.{key}")})
        return out

    def open_launcher_folder(self, key: str) -> bool:
        pattern = LAUNCHER_DIRS.get(key)
        if pattern is None or not Path(expand(pattern)).is_dir():
            return False
        self._open(Path(expand(pattern)))
        return True

    # --- réglages --------------------------------------------------------------------------

    TOGGLES = ("autostart", "include_afk", "import_auto")

    def get_settings(self) -> dict[str, Any]:
        st = self._core.settings
        return {"language": st.get("language"), "autostart": st.get("autostart"),
                "include_afk": st.get("include_afk"), "afk_minutes": st.get("afk_minutes"),
                "afk_choices": list(AFK_CHOICES), "time_format": st.get("time_format"), "import_auto": st.get("import_auto"),
                "instances": [{**e, "id": instance_id(e["path"])} for e in st.get("instances")],
                "aliases": st.get("aliases")}

    def _apply(self, **changes: Any) -> dict[str, Any]:
        try:
            self._core.update_settings(**changes)
            return {"settings": self.get_settings()}
        except ValueError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            log.exception("Réglage impossible")
            return {"error": f"{type(exc).__name__}: {exc}"}

    def set_setting(self, key: str, value: Any) -> dict[str, Any]:
        if key in ("language", "afk_minutes", "time_format") or key in self.TOGGLES:
            return self._apply(**{key: value})
        return {"error": f"réglage inconnu : {key}"}

    def remove_instance(self, instance: str) -> dict[str, Any]:
        """`instance` = identifiant renvoyé par `get_settings` (jamais un chemin)."""
        entries = [e for e in self._core.settings.get("instances") if instance_id(e["path"]) != instance]
        res = self._apply(instances=entries)
        if "settings" in res:
            self._core.refresh_instances()
        return res

    def set_alias(self, kind: str, source: str, display: str) -> dict[str, Any]:
        return self._edit_alias(kind, source, display)

    def remove_alias(self, kind: str, source: str) -> dict[str, Any]:
        return self._edit_alias(kind, source, None)

    def _edit_alias(self, kind: str, source: str, display: str | None) -> dict[str, Any]:
        if kind not in ("servers", "worlds"):
            return {"error": f"type d'alias inconnu : {kind}"}
        aliases = self._core.settings.get("aliases")
        table = {k: v for k, v in aliases[kind].items() if k.casefold() != str(source).strip().casefold()}
        if display is not None:
            if not str(source).strip() or not str(display).strip():
                return {"error": t("ui.settings.alias.empty")}
            if len(str(source)) > ALIAS_MAX or len(str(display)) > ALIAS_MAX:
                return {"error": f"nom trop long (max {ALIAS_MAX} caractères)"}
            table[str(source).strip()] = str(display).strip()
        aliases[kind] = table
        return self._apply(aliases=aliases)

    # --- licence / paliers (inactif tant que features.PAID_ENABLED est faux) -----------------

    def _license(self) -> licensing.License:
        return licensing.current(self._core.settings.get("license"))

    def get_plan(self) -> dict[str, Any]:
        lic = self._license()
        return {"paid_enabled": features.PAID_ENABLED, "tier": lic.tier, "expires": lic.expires,
                "features": features.listing(lic)}

    def set_license(self, token: str) -> dict[str, Any]:
        """Enregistre un jeton de licence après vérification de sa signature (hors ligne). Jeton vide = retrait."""
        token = str(token or "").strip()
        if len(token) > 4096:
            return {"code": "malformed"}
        if token:
            try:
                licensing.verify(token)
            except licensing.LicenseError as exc:
                return {"code": exc.code}
        res = self._apply(license=token or None)
        return {"error": res["error"]} if "error" in res else self.get_plan()

    # --- premier lancement guidé -----------------------------------------------------------

    def onboarding_needed(self) -> bool:
        return not self._core.settings.get("first_run_done")

    def onboarding_instances(self) -> list[dict[str, Any]]:
        try:
            return onboarding.instances_found(self._core.cfg)
        except Exception:
            log.exception("Instances introuvables")
            return []

    def onboarding_preview(self) -> dict[str, Any]:
        try:
            return onboarding.import_preview(self._core.cfg)
        except Exception as exc:
            log.exception("Aperçu de l'import impossible")
            return {"error": f"{type(exc).__name__}: {exc}"}

    def onboarding_import(self) -> dict[str, Any]:
        try:
            return {"added": onboarding.run_import(self._core.cfg)}
        except Exception as exc:
            log.exception("Import impossible")
            return {"error": f"{type(exc).__name__}: {exc}"}

    def migration_status(self) -> dict[str, Any]:
        try:
            st = migration.status()
            return {"available": st.available, "running": st.running, "done": st.done,
                    "target_has_data": st.target_has_data, "can_run": st.can_run,
                    "sessions": st.sessions, "first": st.first, "last": st.last}
        except Exception:
            log.exception("État de la migration v0.1 illisible")
            return {"available": False}

    def migration_run(self) -> dict[str, Any]:
        try:
            counts = migration.migrate()
            return {"sessions": counts["sessions"]}
        except migration.MigrationError as exc:
            return {"code": exc.code}
        except Exception as exc:
            log.exception("Migration v0.1 impossible")
            return {"code": "other", "error": f"{type(exc).__name__}: {exc}"}

    def onboarding_finish(self) -> dict[str, Any]:
        return self._apply(first_run_done=True)

    # --- à propos --------------------------------------------------------------------------

    def about(self) -> dict[str, str]:
        return {"name": brand.APP_NAME, "version": app_version(),
                "publisher": brand.PUBLISHER, "contact": brand.CONTACT,
                "data_dir": str(paths.data_dir()), "config_dir": str(paths.config_dir()),
                "log": str(paths.log_file())}

    def open_log(self) -> None:
        path = paths.log_file()
        self._open(path if path.exists() else path.parent)
