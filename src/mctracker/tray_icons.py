"""Icônes de la zone de notification Grindmeter (kit grindmeter-brand, `kit/app/tray_icons.py`).

Pourquoi ce module : pystray transforme l'image PIL qu'on lui donne en .ico d'une seule
taille, puis la charge avec LR_DEFAULTSIZE (taille « grande icône », 32 px à 100 %) ;
Windows la réduit ensuite à 16 px, ce qui rend les icônes floues. Ici on charge
directement le .ico multi-tailles de l'état (16/20/24/32 px, dessinés au pixel près) à la
taille exacte de la zone de notification ; Windows choisit alors la bonne image.

Les .ico sont dans `mctracker/icons/` ; leurs noms sont les constantes de `status.py`.
S'appuie sur deux méthodes privées de pystray (_assert_icon_handle, _icon_handle), comme
tray.py le fait déjà avec _message_handlers. Si pystray les change, on retombe sur son
comportement normal (l'image PIL de 32 px) : l'icône reste juste, seulement moins nette.

Adaptation au dépôt : pystray n'est importé qu'à la création de l'icône (il ne s'importe pas
sous Linux sans écran : tests WSL / CI) ; `Icon(...)` est donc une fabrique.
"""
from __future__ import annotations

import ctypes
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from .status import AFK, ERROR, IDLE, PAUSED, PLAYING

STATES = (IDLE, PLAYING, AFK, PAUSED, ERROR)
SM_CXSMICON = 49


def icon_path(state: str) -> Path:
    if state not in STATES:
        state = ERROR
    return Path(str(resources.files("mctracker").joinpath("icons", f"grindmeter-{state}.ico")))


def image(state: str) -> Any:
    """Image PIL de l'état (la plus grande du .ico) : pystray en exige une, et elle sert de repli."""
    from PIL import Image
    return Image.open(icon_path(state))


def ensure_dpi_aware() -> None:
    """Même réglage que pywebview (SetProcessDPIAware), mais fait avant la création de l'icône.

    Sans lui, le processus n'est « DPI-aware » qu'à l'ouverture de la fenêtre (et jamais si
    WebView2 manque) : Windows demande alors toujours 16 px et étire l'image à 125–200 %.
    """
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def small_icon_size() -> int:
    """Taille d'icône de la zone de notification : 16 à 100 %, 20 à 125 %, 24 à 150 %, 32 à 200 %."""
    user32 = ctypes.windll.user32
    try:
        return int(user32.GetSystemMetricsForDpi(SM_CXSMICON, user32.GetDpiForSystem()))
    except AttributeError:                      # Windows antérieur à 10 1607
        return int(user32.GetSystemMetrics(SM_CXSMICON))


_ICON_CLASS: Any = None


def _icon_class() -> Any:
    global _ICON_CLASS
    if _ICON_CLASS is not None:
        return _ICON_CLASS
    import pystray

    class _Icon(pystray.Icon):
        """pystray.Icon qui affiche le .ico de l'état courant à la taille exacte du système."""

        def __init__(self, name: str, state: str = IDLE, **kwargs: Any):
            self.gm_state = state
            super().__init__(name, image(state), **kwargs)

        def set_state(self, state: str) -> None:
            self.gm_state = state
            self.icon = image(state)        # le setter de pystray recharge l'icône (_update_icon)

        def _assert_icon_handle(self) -> None:
            if sys.platform != "win32" or getattr(self, "_icon_handle", None):
                return super()._assert_icon_handle()
            try:
                from pystray._util import win32
                size = small_icon_size()
                handle = win32.LoadImage(None, str(icon_path(self.gm_state)), win32.IMAGE_ICON,
                                         size, size, win32.LR_LOADFROMFILE)
            except Exception:
                handle = None
            if handle:
                self._icon_handle = handle
            else:
                super()._assert_icon_handle()

    _ICON_CLASS = _Icon
    return _Icon


def Icon(name: str, state: str = IDLE, **kwargs: Any) -> Any:  # noqa: N802 (nom du kit)
    """Icône pystray de l'état `state` (voir `_icon_class`)."""
    return _icon_class()(name, state=state, **kwargs)
