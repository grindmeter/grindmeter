"""Racines explorées pour proposer le dossier d'un jeu « instance inconnue » (voir recent_log_dirs).

On ne regarde que des emplacements de launchers connus ; `.lunarclient` lui-même est exclu (son
`logs/` est celui du launcher, pas du jeu) : on prend ses `profiles` et `offline`.
"""
from __future__ import annotations

SUGGEST_ROOTS = [
    "%APPDATA%/.minecraft",
    "%APPDATA%/ModrinthApp/profiles",
    "%USERPROFILE%/curseforge/minecraft/Instances",
    "%APPDATA%/PrismLauncher/instances",
    "%APPDATA%/PolyMC/instances",
    "%APPDATA%/ATLauncher/instances",
    "%APPDATA%/gdlauncher_carbon/data/instances",
    "%APPDATA%/gdlauncher_next/instances",
    "%USERPROFILE%/.lunarclient/profiles",
    "%USERPROFILE%/.lunarclient/offline",
]
