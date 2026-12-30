"""Traductions FR / EN : catalogues JSON (`locales/<langue>.json`), clés à plat « zone.nom ».

`t("tray.today", time="1h30m")`. Clé absente de la langue courante : repli sur l'anglais, puis sur
la clé elle-même (jamais d'exception à l'affichage). Les tests vérifient que fr et en ont les
mêmes clés et les mêmes `{paramètres}`.
"""
from __future__ import annotations

import json
import locale
import logging
import re
import sys
from functools import lru_cache
from importlib import resources

log = logging.getLogger("mctracker.i18n")

SUPPORTED = ("fr", "en")
FALLBACK = "en"
_current = FALLBACK


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, str]:
    try:
        text = resources.files("mctracker").joinpath("locales", f"{lang}.json").read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, ValueError):
        log.exception("Catalogue %s illisible", lang)
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)}


def system_language() -> str:
    """Langue de l'interface Windows (« fr-FR » -> fr) ; en si autre ou inconnue."""
    name = ""
    try:
        if sys.platform == "win32":
            import ctypes
            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):  # type: ignore[attr-defined]
                name = buf.value
        if not name:
            name = locale.getlocale()[0] or ""
    except Exception:
        name = ""
    return _supported(name)


def _supported(name: str) -> str:
    lang = re.split(r"[-_]", name.lower())[0]
    return lang if lang in SUPPORTED else FALLBACK


def resolve(setting: str | None) -> str:
    """Réglage (« auto », « fr », « fr-FR », « en_US »…) -> langue supportée."""
    if not setting or setting == "auto":
        return system_language()
    return _supported(setting)


def set_language(setting: str | None) -> str:
    global _current
    _current = resolve(setting)
    return _current


def language() -> str:
    return _current


def t(key: str, **params: object) -> str:
    text = catalog(_current).get(key)
    if text is None:
        text = catalog(FALLBACK).get(key, key)
    if params:
        try:
            return text.format(**params)
        except (KeyError, IndexError, ValueError):
            log.warning("Paramètres incorrects pour %s : %r", key, params)
    return text
