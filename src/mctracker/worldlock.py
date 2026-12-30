"""Monde solo ouvert ? Test de lecture d'1 octet sur `saves/<monde>/session.lock`.

Minecraft garde un verrou exclusif sur ce fichier (FileChannel.tryLock) tant que le monde est
ouvert. Sous Windows, lire un octet d'une région verrouillée échoue (ERROR_LOCK_VIOLATION). On
ne fait **que** cette lecture : jamais de verrou de notre côté (on risquerait d'empêcher le jeu
d'ouvrir le monde), jamais d'écriture. Aucune inspection du processus du jeu.

Sous Linux/macOS le verrou est consultatif : la lecture réussit toujours, donc « fermé » partout
(le tracker tourne sous Windows ; les tests simulent l'échec).
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable

log = logging.getLogger("mctracker.worldlock")

LOCKED_WINERRORS = (32, 33)     # ERROR_SHARING_VIOLATION (ouverture), ERROR_LOCK_VIOLATION


def is_locked(lock_file: Path) -> bool | None:
    """True = verrouillé (monde ouvert), False = libre, None = indéterminé (fichier absent…).

    Mesuré sous Windows 11 / Python 3.14 avec un verrou Java identique à celui de Minecraft :
    l'ouverture réussit, `read(1)` lève PermissionError (errno 13, sans winerror) tant que le
    verrou est tenu. Une PermissionError dès l'ouverture n'est PAS un verrou : indéterminé."""
    try:
        f = open(lock_file, "rb", buffering=0)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if getattr(exc, "winerror", None) in LOCKED_WINERRORS:
            return True
        log.debug("session.lock non ouvrable (%s) : indéterminé", exc)
        return None
    try:
        f.read(1)
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if getattr(exc, "winerror", None) in LOCKED_WINERRORS:
            return True
        log.debug("session.lock illisible (%s) : indéterminé", exc)
        return None
    finally:
        f.close()


def open_worlds(saves_dirs: list[Path], probe: Callable[[Path], bool | None] = is_locked) -> list[str]:
    """Noms (= noms des dossiers) des mondes ouverts dans ces dossiers `saves`."""
    out: list[str] = []
    for saves in saves_dirs:
        try:
            names = sorted(e.name for e in os.scandir(saves) if e.is_dir())
        except OSError:
            continue
        out += [n for n in names if probe(saves / n / "session.lock")]
    return out
