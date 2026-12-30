"""Identité de l'appli, en un seul endroit (nom définitif : Grindmeter, slug grindmeter)."""
from __future__ import annotations

APP_NAME = "Grindmeter"              # affiché (fenêtre, tray, notifications, Run du registre)
APP_ID = "Grindmeter"                # identifiant sans espace (dossiers, mutex, AppUserModelID)
DIR_NAME = APP_ID                    # %APPDATA%\<DIR_NAME>, %LOCALAPPDATA%\<DIR_NAME>
RUN_VALUE_NAME = APP_NAME            # valeur HKCU\...\Run (≠ « MC Playtime Tracker » de la v0.1)

# v0.1 : ses dossiers sont lus (migration, détection « la v0.1 tourne »), jamais modifiés.
LEGACY_DIR_NAME = "mc-tracker"
LEGACY_RUN_VALUE_NAME = "MC Playtime Tracker"
SLUG = "grindmeter"

# Mention exigée par les règles d'usage de Mojang (texte exact, en anglais dans toutes les langues) : assistant,
# À propos, pied de la fenêtre, installeur (page d'information + propriétés), propriétés de l'exe.
# Éditeur et contact, exigés par Mojang même pour une appli gratuite (« Essential guidelines » : un e-mail, pas un
# lien de forum ou de chat). Vides = pas encore choisis : `packaging/build.py --release` refuse de construire.
PUBLISHER = "Vidar"
CONTACT = "grindmeter@proton.me"

LEGAL_NOTICE = "NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT."
