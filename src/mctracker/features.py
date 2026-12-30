"""Fonctionnalités et paliers (freemium, voir docs/FREEMIUM.md). **Tout est gratuit tant que
`PAID_ENABLED` est faux** (phase 1) : le verrouillage est en place mais inactif.

LE découpage gratuit / premium est le dictionnaire `CATALOG` ci-dessous, et nulle part ailleurs :
changer le palier d'une fonction = changer une ligne ici. Le reste de l'appli ne décide jamais
« payant ou non » autrement que par `has(...)` / `require(...)`.

Principes (FREEMIUM.md §1) : le suivi, l'historique et l'export de ses propres données restent
gratuits pour toujours ; le premium vend du confort, jamais la capacité de base. Un test
(`tests/test_features.py`) garde ces fonctions gratuites hors du palier payant.
"""
from __future__ import annotations

from . import licensing

PAID_ENABLED = False                    # passer à True seulement à la sortie de la phase payante

FREE, PRO = "free", "pro"
TIER_RANK = {FREE: 0, PRO: 1}

# nom de la fonction -> palier minimal. C'est ICI qu'on déplace une fonction d'un palier à l'autre.
CATALOG: dict[str, str] = {
    # --- gratuit, pour toujours (ne jamais passer en PRO : principe n° 1) ---
    "tracking": FREE,             # détection, sessions, solo / multi / file / AFK
    "all_launchers": FREE,        # tous les launchers, ajout manuel de dossier, Lunar
    "history_import": FREE,       # import des anciens logs, migration v0.1
    "basic_stats": FREE,          # jour / semaine / mois / tout, par serveur / monde / instance
    "settings": FREE,             # AFK, langue, alias, démarrage auto
    "export_csv": FREE,           # export complet de SES données
    "manual_backup": FREE,        # sauvegarde manuelle de la base
    # --- Grindmeter Plus ---
    "goals": PRO,                 # objectifs, alertes, séries, bilan hebdomadaire
    "reports": PRO,               # bilan mensuel / annuel partageable
    "advanced_analytics": PRO,    # comparaisons de périodes, tendances, vues enregistrées
    "widgets": PRO,               # overlay / widget de bureau, statut Discord, exports Notion / Sheets
    "auto_backup": PRO,           # sauvegarde automatique planifiée
    "sync": PRO,                  # synchronisation multi-PC chiffrée (abonnement)
    "family_profiles": PRO,       # profils familiaux
}

# Vue dérivée (compatibilité) : seulement les fonctions payantes. Ne pas l'éditer : modifier CATALOG.
REQUIRED_TIER: dict[str, str] = {k: v for k, v in CATALOG.items() if v != FREE}


class FeatureLocked(Exception):
    """Fonction du palier payant demandée sans licence valide."""

    def __init__(self, feature: str, tier: str):
        super().__init__(f"{feature} nécessite le palier {tier}")
        self.feature, self.tier = feature, tier


def tier_of(feature: str) -> str:
    return REQUIRED_TIER.get(feature, FREE)


def has(feature: str, lic: licensing.License = licensing.FREE, *, now: float | None = None) -> bool:
    need = tier_of(feature)
    if not PAID_ENABLED or need == FREE:
        return True
    import time
    if lic.expired(time.time() if now is None else now):
        return False
    return TIER_RANK[lic.tier] >= TIER_RANK[need]


def require(feature: str, lic: licensing.License = licensing.FREE, *, now: float | None = None) -> None:
    """Lève FeatureLocked si la fonction est verrouillée (à appeler à l'entrée de la fonction payante)."""
    if not has(feature, lic, now=now):
        raise FeatureLocked(feature, tier_of(feature))


def listing(lic: licensing.License = licensing.FREE, *, now: float | None = None) -> list[dict]:
    """Catalogue pour l'interface : nom, palier, disponible ou non."""
    return [{"name": name, "tier": tier, "available": has(name, lic, now=now)} for name, tier in CATALOG.items()]
