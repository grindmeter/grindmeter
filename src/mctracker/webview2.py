"""Détection du runtime WebView2 (nécessaire à la fenêtre pywebview). Lecture seule du registre."""
from __future__ import annotations

import sys

CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
KEYS = (
    ("HKLM", rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{CLIENT_GUID}"),
    ("HKLM", rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{CLIENT_GUID}"),
    ("HKCU", rf"Software\Microsoft\EdgeUpdate\Clients\{CLIENT_GUID}"),
)
DOWNLOAD_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"


def version(reader=None) -> str | None:
    """Version du runtime installé, None s'il est absent. `reader(hive, key)` -> valeur `pv` ou None."""
    reader = reader or _read_registry
    for hive, key in KEYS:
        pv = reader(hive, key)
        if isinstance(pv, str) and pv and pv != "0.0.0.0":
            return pv
    return None


def installed(reader=None) -> bool:
    if sys.platform != "win32" and reader is None:
        return True                      # hors Windows : sans objet (tests, dev)
    return version(reader) is not None


def _read_registry(hive: str, key: str) -> object | None:
    if sys.platform != "win32":
        return None
    import winreg
    root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(root, key) as h:
            return winreg.QueryValueEx(h, "pv")[0]
    except OSError:
        return None
