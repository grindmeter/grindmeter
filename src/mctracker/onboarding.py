"""Premier lancement guidé : instances trouvées, aperçu et import de l'historique.

Aucune interface ici : `WindowApi` expose ces fonctions à l'assistant (shell.js).
L'aperçu n'écrit rien (plan appliqué à une base en mémoire, comme `mctracker import --dry-run`).
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from . import importer as imp
from . import paths, stats
from .discovery import InstanceResolver, discover
from .store import Store

log = logging.getLogger("mctracker.onboarding")


STALE_AFTER = 182 * 86400          # ~6 mois sans log : instance masquée par défaut dans l'assistant


def last_active(game_dir: str | None) -> float | None:
    """Dernière activité d'une instance = date du log le plus récent (`logs/latest.log`, ou le dossier
    `logs` lui-même, modifié quand log4j y archive un fichier). Dates seulement (stat), aucun contenu lu.
    None : aucun log (jamais lancée, ou logs ailleurs)."""
    if not game_dir:
        return None
    logs = Path(game_dir) / "logs"
    found = []
    for p in (logs / "latest.log", logs):
        try:
            found.append(p.stat().st_mtime)
        except OSError:
            pass
    return max(found) if found else None


def instances_found(cfg: dict[str, Any], *, now: float | None = None) -> list[dict[str, Any]]:
    """Instances découvertes (launchers connus + dossiers ajoutés à la main), avec la date de dernière
    activité ; `stale` = rien depuis plus de 6 mois (ex. ancien dossier Lunar `offline\\multiver`)."""
    now = time.time() if now is None else now
    out: list[dict[str, Any]] = []
    for i in discover(cfg, InstanceResolver(cfg)):
        last = last_active(i.game_dir)
        out.append({"name": i.name, "launcher": i.launcher, "game_dir": i.game_dir, "last_active": last,
                    "stale": last is not None and now - last > STALE_AFTER})
    return sorted(out, key=lambda d: (d["launcher"], d["name"].casefold()))


def import_preview(cfg: dict[str, Any]) -> dict[str, Any]:
    """Ce que l'import ajouterait : fichiers, sessions, période, temps de jeu par instance."""
    store = Store(paths.db_file())
    try:
        importer = imp.Importer(cfg)
        plan = importer.plan(store)
    finally:
        store.close()
    out: dict[str, Any] = {"files": len(plan.files) + plan.known + plan.waiting,
                           "sessions": len(plan.sessions), "first": None, "last": None,
                           "play": 0.0, "total": 0.0, "instances": []}
    if not plan.sessions:
        return out
    include_afk = bool(cfg.get("stats", {}).get("include_afk", False))
    mem = Store(":memory:")
    try:
        importer.apply(mem, plan)
        slices = stats.load(mem, aliases=stats.aliases_from_cfg(cfg))
        tot = stats.totals(slices)
        out.update(first=min(s.start for s in plan.sessions), last=max(s.end for s in plan.sessions),
                   play=tot.play(include_afk), total=tot.total)
        rows = sorted(stats.by_instance(slices).items(), key=lambda kv: -kv[1].total)
        out["instances"] = [{"name": k, "play": v.play(include_afk),
                             "sessions": sum(1 for s in plan.sessions if s.instance == k)}
                            for k, v in rows]
    finally:
        mem.close()
    return out


def run_import(cfg: dict[str, Any]) -> int:
    """Import réel (sauvegarde avant d'ajouter). Renvoie le nombre de sessions ajoutées.
    Marque les fichiers examinés : l'import auto s'active ensuite tout seul."""
    store = Store(paths.db_file())
    try:
        importer = imp.Importer(cfg)
        plan = importer.plan(store)
        if plan.sessions:
            log.info("Import (assistant) : sauvegarde %s", imp.backup(store))
        added = importer.apply(store, plan)
        log.info("Import (assistant) : %d fichier(s), %d session(s) ajoutée(s)", len(plan.files), added)
        return added
    finally:
        store.close()
