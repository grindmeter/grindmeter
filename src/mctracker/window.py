"""Fenêtre unique (pywebview/WebView2) : Accueil, Stats, À propos.

- `webview.start()` doit tourner dans le thread principal ; l'icône du tray (pystray) et le suivi
  (AppCore) ont leurs propres threads.
- Fermer la fenêtre la **cache** (le suivi continue, l'icône reste) ; seul « Quitter » du tray la
  détruit.
- Lancée au démarrage de Windows (`--at-login`) : fenêtre créée cachée.
- Données de WebView2 dans `paths.webview_dir()` (%LOCALAPPDATA%\\Grindmeter\\webview), pas dans %TEMP% :
  sans `storage_path`, pywebview 6 prend un dossier temporaire jamais supprimé si l'appli est tuée.
  Mode privé gardé (rien de persistant côté page ; pywebview vide ce dossier à la fermeture).
- La page est ouverte en **URL `file://`** : avec un simple chemin, pywebview démarre un serveur HTTP local
  (Bottle sur 127.0.0.1, port aléatoire, avec un point d'entrée `js_api` en CORS `*`) pour la servir.
  Vérifié sous Windows : en `file://`, aucun port en écoute, scripts, SVG et js_api fonctionnent sous la CSP.
"""
from __future__ import annotations

import json
import logging
from importlib import resources
from pathlib import Path
from typing import Any

from . import brand, paths
from .api import WindowApi

log = logging.getLogger("mctracker.window")

INDEX = Path(str(resources.files("mctracker.web").joinpath("static", "index.html")))
SIZE, MIN_SIZE = (1100, 780), (760, 560)


class AppWindow:
    def __init__(self, api: WindowApi, *, hidden: bool = False):
        import webview

        self._webview = webview
        self._quitting = False
        self.window = webview.create_window(
            brand.APP_NAME, url=INDEX.as_uri(), js_api=api, width=SIZE[0], height=SIZE[1],
            min_size=MIN_SIZE, hidden=hidden, text_select=True)
        self.window.events.closing += self._on_closing
        api._pick = self._pick_folder
        api._save = self._save_file

    def _pick_folder(self) -> str | None:
        res = self.window.create_file_dialog(self._webview.FileDialog.FOLDER)
        return res[0] if res else None

    def _save_file(self, suggested: str) -> str | None:
        """Boîte « Enregistrer sous » native (Windows demande lui-même avant d'écraser un fichier)."""
        res = self.window.create_file_dialog(self._webview.FileDialog.SAVE, save_filename=suggested,
                                             file_types=("CSV (*.csv)",))
        if isinstance(res, str):
            return res or None
        return res[0] if res else None

    def _on_closing(self) -> bool:
        if self._quitting:
            return True
        self.window.hide()
        return False                     # annule la fermeture : on garde le suivi et l'icône

    def show(self, tab: str | None = None) -> None:
        try:
            self.window.show()
            self.window.restore()
            if tab:
                self.window.evaluate_js(f"window.showTab && window.showTab({json.dumps(tab)})")
        except Exception:
            log.exception("Ouverture de la fenêtre impossible")

    def run(self, on_started: Any = None) -> None:
        """Bloquant (thread principal) jusqu'à `quit()`."""
        self._webview.start(on_started, **start_options())

    def quit(self) -> None:
        """Détruit la fenêtre : `run()` rend la main et le processus peut se terminer (appelé par
        « Quitter » depuis le thread de l'icône)."""
        self._quitting = True
        try:
            self.window.destroy()
        except Exception:
            log.exception("Fermeture de la fenêtre impossible")


def start_options() -> dict[str, Any]:
    """Options de `webview.start` : profil WebView2 dans notre sous-dossier réservé, mode privé."""
    storage = paths.webview_dir()
    if storage == paths.data_dir() or storage.parent != paths.data_dir():     # pywebview le vide en entier
        raise RuntimeError(f"dossier WebView2 non réservé : {storage}")
    return {"private_mode": True, "storage_path": str(storage)}
