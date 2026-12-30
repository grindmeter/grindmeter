"""Deuxième lancement : demande à l'instance déjà en cours d'ouvrir sa fenêtre.

Un événement Windows nommé, propre au dossier de données (l'appli installée et une version de test ne se
réveillent pas l'une l'autre) et à la session Windows (`Local\\`). Il ne transporte aucune donnée : le pire qu'un
autre programme puisse faire en le signalant est d'afficher la fenêtre. Pas de port, pas de fichier.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from . import brand

log = logging.getLogger("mctracker.wakeup")

EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0
INFINITE = 0xFFFFFFFF
ASFW_ANY = 0xFFFFFFFF


def event_name(lock_file: Path) -> str:
    key = os.path.normcase(os.path.abspath(lock_file))
    return f"Local\\{brand.APP_ID}-show-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:16]}"


def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)      # type: ignore[attr-defined]
    k.CreateEventW.argtypes, k.CreateEventW.restype = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR], w.HANDLE
    k.OpenEventW.argtypes, k.OpenEventW.restype = [w.DWORD, w.BOOL, w.LPCWSTR], w.HANDLE
    k.SetEvent.argtypes, k.SetEvent.restype = [w.HANDLE], w.BOOL
    k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [w.HANDLE, w.DWORD], w.DWORD
    k.CloseHandle.argtypes, k.CloseHandle.restype = [w.HANDLE], w.BOOL
    return k


def request_show(lock_file: Path) -> bool:
    """Signale l'instance en cours. False si elle n'écoute pas (pas de fenêtre, en train de s'arrêter…)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        k = _kernel32()
        handle = k.OpenEventW(EVENT_MODIFY_STATE, False, event_name(lock_file))
        if not handle:
            return False
        try:
            # ce processus vient d'être lancé par l'utilisateur : il a le droit de céder le premier plan
            ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_uint(ASFW_ANY))
            return bool(k.SetEvent(handle))
        finally:
            k.CloseHandle(handle)
    except Exception:
        log.exception("Réveil de l'instance en cours impossible")
        return False


class ShowListener:
    """Attend les demandes dans un thread à lui et appelle `on_show` à chacune."""

    def __init__(self, lock_file: Path, on_show: Callable[[], None]):
        self._name, self._on_show = event_name(lock_file), on_show
        self._k: Any = None
        self._handle: Any = None
        self._thread: threading.Thread | None = None
        self._stopping = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            self._k = _kernel32()
            self._handle = self._k.CreateEventW(None, False, False, self._name)     # remis à zéro tout seul
            if not self._handle:
                raise OSError("CreateEventW")
        except Exception:
            log.exception("Écoute du deuxième lancement impossible")
            return False
        self._thread = threading.Thread(target=self._run, name="wakeup", daemon=True)
        self._thread.start()
        return True

    def _run(self) -> None:
        while self._k.WaitForSingleObject(self._handle, INFINITE) == WAIT_OBJECT_0 and not self._stopping:
            log.info("Deuxième lancement : ouverture de la fenêtre")
            try:
                self._on_show()
            except Exception:
                log.exception("Ouverture de la fenêtre impossible")

    def stop(self) -> None:
        if self._thread is None:
            return
        self._stopping = True
        self._k.SetEvent(self._handle)
        self._thread.join(2)
        if not self._thread.is_alive():
            self._k.CloseHandle(self._handle)
        self._thread = None
