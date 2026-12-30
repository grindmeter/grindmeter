"""Export CSV des segments (gratuit) : partagé par `mctime export` et le bouton « Exporter (CSV) » de Stats.

Une ligne par segment, découpée aux minuits (colonne `date` = jour local), `;` et UTF-8 avec BOM (Excel FR).
Les textes qui commencent par `= + - @` (tabulation, retour chariot) sont préfixés d'une apostrophe : un nom de
serveur ou de monde ne doit jamais devenir une formule dans un tableur (injection CSV).
"""
from __future__ import annotations

import csv
import os
import tempfile
import time
from pathlib import Path
from typing import Iterable, TextIO

from . import stats
from .stats import Slice

CSV_COLUMNS = ("session", "instance", "launcher", "source", "date", "start", "end", "seconds",
               "duration", "state", "server", "world", "afk")

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def cell(text: str | None) -> str:
    """Texte sans risque pour un tableur (pas de formule)."""
    text = text or ""
    return "'" + text if text.startswith(_FORMULA_START) else text


def write_csv(slices: Iterable[Slice], out: TextIO, sep: str = ";") -> int:
    w = csv.writer(out, delimiter=sep, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    n = 0
    for day, s in stats.split_days(slices):
        sec = int(round(s.seconds))
        w.writerow([s.session_id, cell(s.instance), cell(s.launcher), s.source, day.isoformat(),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s.start)),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s.end)), sec,
                    f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}", s.state,
                    cell(s.server), cell(s.world), "" if s.afk is None else s.afk])
        n += 1
    return n


def save_csv(slices: Iterable[Slice], dest: Path, sep: str = ";") -> int:
    """Écrit le CSV dans `dest` via un fichier temporaire du même dossier puis un remplacement : un disque
    plein ou une erreur en cours de route ne laisse jamais un fichier à moitié écrit (ni n'abîme l'ancien)."""
    dest = Path(dest)
    fd, tmp = tempfile.mkstemp(prefix=".grindmeter-export-", suffix=".tmp", dir=dest.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as fh:
            n = write_csv(slices, fh, sep)
        os.replace(tmp, dest)
        return n
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def default_name(now: float | None = None) -> str:
    return time.strftime("grindmeter-%Y-%m-%d.csv", time.localtime(now))
