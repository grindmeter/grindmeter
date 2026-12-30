"""Migration v0.1 -> Grindmeter : reprise de l'historique (base SQLite) de la v0.1.

Garanties :
- la v0.1 n'est **jamais modifiée** : sa base est ouverte en lecture seule (`mode=ro`), son verrou
  est seulement testé par une lecture (aucun fichier créé, aucun verrou pris durablement) ;
- refus tant que la v0.1 tourne (deux trackers compteraient tout en double) ;
- refus si la base de Grindmeter contient déjà des sessions (jamais de fusion) ou si la migration a
  déjà été faite (marqueur `migration-v01.json`) ;
- insertion dans la base de Grindmeter en **une transaction** (`BEGIN IMMEDIATE`, v0.1 attachée en
  lecture seule), comptes vérifiés, rollback au moindre doute ; jamais de remplacement de fichier (le
  suivi tient la base ouverte).
Les réglages (config.toml v0.1 -> settings.json) sont migrés ailleurs (`settings.py`).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .store import SCHEMA_VERSION, Store

log = logging.getLogger("mctracker.migration")

MARKER = "migration-v01.json"


class MigrationError(RuntimeError):
    """`code` : v01_running | already_done | target_not_empty | no_source | too_recent | verify_failed."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def marker_file() -> Path:
    return paths.data_dir() / MARKER


def legacy_running(lock: Path | None = None) -> bool:
    """La v0.1 tient-elle son verrou ? Test en **lecture seule** : Windows verrouille l'octet 0
    (lecture refusée tant que le verrou est pris), Linux : verrou partagé non bloquant refusé
    tant qu'un verrou exclusif existe. Fichier absent = la v0.1 ne tourne pas."""
    lock = lock or paths.legacy_lock_file()
    try:
        fh = open(lock, "rb")
    except OSError:
        return False
    try:
        if sys.platform == "win32":
            try:
                fh.read(1)
            except OSError:
                return True
            return False
        import fcntl
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


@dataclass(frozen=True)
class Status:
    available: bool            # une base v0.1 existe
    running: bool              # la v0.1 tourne
    done: bool                 # migration déjà faite
    target_has_data: bool      # la base Grindmeter a déjà des sessions
    sessions: int = 0
    first: float | None = None
    last: float | None = None

    @property
    def can_run(self) -> bool:
        return self.available and not self.running and not self.done and not self.target_has_data


def _count_sessions(db: Path) -> tuple[int, float | None, float | None]:
    if not db.exists():
        return 0, None, None
    store = Store(db, readonly=True)
    try:
        n, first, last = store.db.execute(
            'SELECT COUNT(*), MIN(start), MAX(COALESCE("end", heartbeat, start)) FROM sessions').fetchone()
        return n, first, last
    except sqlite3.Error:
        return 0, None, None
    finally:
        store.close()


def status(*, source: Path | None = None, target: Path | None = None) -> Status:
    source, target = source or paths.legacy_db_file(), target or paths.db_file()
    available = source.exists()
    n, first, last = _count_sessions(source) if available else (0, None, None)
    return Status(available=available and n > 0, running=legacy_running() if available else False,
                  done=marker_file().exists(), target_has_data=_count_sessions(target)[0] > 0,
                  sessions=n, first=first, last=last)


TABLES = ("sessions", "segments", "import_files")


def _columns(db: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in db.execute(f"PRAGMA {schema}.table_info({table})")]


def migrate(*, source: Path | None = None, target: Path | None = None) -> dict:
    """Copie l'historique v0.1 dans la base de Grindmeter. Renvoie {sessions, segments}.

    On **insère dans** la base de Grindmeter (jamais de remplacement de fichier : le suivi la tient
    ouverte), en une seule transaction `BEGIN IMMEDIATE` ; la base v0.1 est attachée en lecture
    seule. Vérifié dans la transaction (comptes identiques, base cible vide), sinon rollback."""
    source, target = source or paths.legacy_db_file(), target or paths.db_file()
    if not source.exists():
        raise MigrationError("no_source")
    if legacy_running():
        raise MigrationError("v01_running")
    if marker_file().exists():
        raise MigrationError("already_done")

    Store(source, readonly=True).close()          # RuntimeError si la base est trop récente
    Store(target).close()                         # crée / met à jour le schéma de la cible
    db = sqlite3.connect(target.resolve().as_uri(), uri=True, isolation_level=None, timeout=30)
    counts: dict[str, int] = {}
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("ATTACH DATABASE ? AS old", (source.resolve().as_uri() + "?mode=ro",))
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT COUNT(*) FROM main.sessions").fetchone()[0] > 0:
                raise MigrationError("target_not_empty")
            for table in TABLES:
                if not db.execute("SELECT 1 FROM old.sqlite_master WHERE type='table' AND name=?",
                                  (table,)).fetchone():
                    continue
                cols = [c for c in _columns(db, "old", table) if c in _columns(db, "main", table)]
                names = ", ".join(f'"{c}"' for c in cols)
                db.execute(f"INSERT INTO main.{table} ({names}) SELECT {names} FROM old.{table}")
                counts[table] = db.execute(f"SELECT COUNT(*) FROM old.{table}").fetchone()[0]
                if db.execute(f"SELECT COUNT(*) FROM main.{table}").fetchone()[0] != counts[table]:
                    raise MigrationError("verify_failed", table)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    finally:
        db.close()
    marker_file().parent.mkdir(parents=True, exist_ok=True)
    marker_file().write_text(json.dumps({"from": str(source), "at": time.time(), **counts,
                                         "schema": SCHEMA_VERSION}), encoding="utf-8")
    log.info("Migration v0.1 : %d session(s), %d segment(s) reprises de %s", counts.get("sessions", 0),
             counts.get("segments", 0), source)
    return {"sessions": counts.get("sessions", 0), "segments": counts.get("segments", 0)}
