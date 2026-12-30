"""Lecture incrémentale de `logs/latest.log` (équivalent de `tail -f`).

- Le fichier est ouvert, lu puis REFERMÉ à chaque cycle : garder un handle ouvert empêcherait
  log4j de renommer `latest.log` au lancement suivant du jeu (Windows).
- On ne lit que des lignes complètes ; une ligne en cours d'écriture attend le cycle suivant.
- Au lancement, le jeu archive l'ancien `latest.log` puis en crée un nouveau. Tant que le fichier
  n'a pas été modifié depuis le démarrage du processus, c'est celui de la partie précédente :
  on ne le lit pas. (On ne se fie pas à la date de création : sous NTFS, le « tunneling » peut
  redonner au nouveau fichier la date de création de l'ancien.)
- Recréation détectée (identité du fichier qui change, ou taille qui diminue) : relecture du début.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("mctracker.tailer")

MAX_READ = 8 * 1024 * 1024   # au plus 8 Mo par cycle (premier passage sur un gros log)


class LogTail:
    def __init__(self, path: Path | str, *, not_before: float = 0.0, slack: float = 5.0):
        self.path = Path(path)
        self.not_before = not_before - slack
        self.offset = 0
        self.identity: tuple[int, int] | None = None
        self.ready = False
        self.resets = 0

    def read_new(self) -> list[str] | None:
        """Nouvelles lignes complètes, ou None si le log n'est pas (encore) disponible."""
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        if not self.ready:
            if st.st_mtime < self.not_before:
                return None  # encore le log de la partie précédente
            self.ready = True
            self.identity = (st.st_dev, st.st_ino)
            log.info("Suivi de %s", self.path)
        ident = (st.st_dev, st.st_ino)
        if ident != self.identity or st.st_size < self.offset:
            log.info("%s recréé : relecture depuis le début", self.path)
            self.identity = ident
            self.offset = 0
            self.resets += 1
        if st.st_size == self.offset:
            return []
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.offset)
                data = fh.read(MAX_READ)
        except OSError as exc:
            log.debug("Lecture impossible de %s : %s", self.path, exc)
            return None
        end = data.rfind(b"\n")
        if end < 0:
            if len(data) >= MAX_READ:      # « ligne » de 8 Mo sans retour à la ligne : on l'abandonne
                self.offset += len(data)
            return []  # ligne incomplète
        self.offset += end + 1
        return data[: end + 1].decode("utf-8", errors="replace").splitlines()
