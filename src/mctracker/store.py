"""Stockage SQLite (WAL) des sessions de jeu et de leurs segments.

- Une **session** = un processus Minecraft (pid + heure de création), du lancement à la fermeture.
- Un **segment** = une tranche de session dans un état donné (MENU/SOLO/MULTI/QUEUE) avec
  le drapeau AFK. Un seul segment ouvert (end IS NULL) par session ouverte.
- Tous les timestamps sont des secondes epoch UTC (REAL).
- `heartbeat` est mis à jour à chaque cycle : c'est la dernière preuve que la session tournait.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

log = logging.getLogger("mctracker.store")

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id             INTEGER PRIMARY KEY,
    pid            INTEGER,
    proc_ctime     REAL,               -- heure de création du processus (avec pid : identité)
    start          REAL NOT NULL,
    "end"          REAL,               -- NULL tant que la session est ouverte
    heartbeat      REAL NOT NULL,
    instance       TEXT NOT NULL,
    game_dir       TEXT,
    launcher       TEXT,
    mc_version     TEXT,
    loader         TEXT,
    loader_version TEXT,
    source         TEXT NOT NULL DEFAULT 'live' CHECK (source IN ('live', 'import')),
    import_key     TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS sessions_start ON sessions(start);
CREATE INDEX IF NOT EXISTS sessions_end ON sessions("end");
CREATE INDEX IF NOT EXISTS sessions_open ON sessions("end") WHERE "end" IS NULL;
CREATE INDEX IF NOT EXISTS sessions_proc ON sessions(pid, proc_ctime);

CREATE TABLE IF NOT EXISTS segments (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    state      TEXT NOT NULL CHECK (state IN ('MENU', 'SOLO', 'MULTI', 'QUEUE')),
    server     TEXT,
    world      TEXT,
    afk        INTEGER,                -- 0/1, NULL = inconnu (imports)
    start      REAL NOT NULL,
    "end"      REAL
);
CREATE INDEX IF NOT EXISTS segments_session ON segments(session_id);
CREATE INDEX IF NOT EXISTS segments_start ON segments(start);

-- v2 : fichiers de log déjà examinés par l'import (pour ne pas les relire à chaque démarrage)
CREATE TABLE IF NOT EXISTS import_files (
    dir_key     TEXT NOT NULL,          -- gameDir normalisé (discovery.norm)
    name        TEXT NOT NULL,          -- 2026-09-18-1.log.gz, latest.log
    size        INTEGER NOT NULL,
    mtime       REAL NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('imported', 'covered', 'empty', 'unreadable')),
    start       REAL,
    "end"       REAL,
    seen_at     REAL NOT NULL,
    PRIMARY KEY (dir_key, name)
);
"""

STATES = ("MENU", "SOLO", "MULTI", "QUEUE")


@dataclass(frozen=True)
class Session:
    id: int
    pid: int | None
    proc_ctime: float | None
    start: float
    end: float | None
    heartbeat: float
    instance: str
    game_dir: str | None
    launcher: str | None
    mc_version: str | None
    loader: str | None
    loader_version: str | None
    source: str

    @property
    def proc_key(self) -> tuple[int, float] | None:
        if self.pid is None or self.proc_ctime is None:
            return None
        return (self.pid, self.proc_ctime)


@dataclass(frozen=True)
class Segment:
    id: int
    session_id: int
    state: str
    server: str | None
    world: str | None
    afk: int | None
    start: float
    end: float | None


_SESSION_COLS = ("id, pid, proc_ctime, start, \"end\", heartbeat, instance, game_dir, launcher, "
                 "mc_version, loader, loader_version, source")
_SEGMENT_COLS = 'id, session_id, state, server, world, afk, start, "end"'


class Store:
    def __init__(self, path: Path | str, *, readonly: bool = False):
        """`readonly` : connexion en lecture seule (dashboard, `mctime`), aucune écriture
        possible, même par erreur. `:memory:` : base jetable (démo), partageable entre threads."""
        self.path = Path(path)
        memory = str(path) == ":memory:"
        if readonly:
            if memory:
                raise ValueError("une base en mémoire ne peut pas être ouverte en lecture seule")
            uri = self.path.resolve().as_uri() + "?mode=ro"
            self.db = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=10,
                                      check_same_thread=False)
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"Base {self.path} en version {version}, trop récente")
            return
        if not memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), isolation_level=None, timeout=10,
                                  check_same_thread=not memory)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def close(self) -> None:
        self.db.close()

    # --- schéma -----------------------------------------------------------------

    def _migrate(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"Base {self.path} en version {version}, trop récente pour ce tracker")
        if version < SCHEMA_VERSION:
            with self.tx():
                for stmt in _SCHEMA.split(";"):
                    if stmt.strip():
                        self.db.execute(stmt)
                self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        # index ajoutés après coup (perf, voir docs/PERF.md) : sans changer la version du schéma, pour que
        # la v0.1 puisse encore lire une base copiée ; idempotent
        self.db.execute('CREATE INDEX IF NOT EXISTS sessions_end ON sessions("end")')

    def tx(self) -> "_Tx":
        return _Tx(self.db)

    # --- sessions ---------------------------------------------------------------

    def open_session(self, *, pid: int, proc_ctime: float, start: float, instance: str,
                     game_dir: str | None = None, launcher: str | None = None,
                     mc_version: str | None = None, loader: str | None = None,
                     loader_version: str | None = None, state: str = "MENU",
                     afk: int | None = 0) -> int:
        """Crée une session ouverte et son premier segment."""
        with self.tx():
            cur = self.db.execute(
                "INSERT INTO sessions (pid, proc_ctime, start, heartbeat, instance, game_dir, "
                "launcher, mc_version, loader, loader_version, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'live')",
                (pid, proc_ctime, start, start, instance, game_dir, launcher, mc_version,
                 loader, loader_version),
            )
            sid = cur.lastrowid  # type: ignore[return-value]
            self._insert_segment(sid, state, None, None, afk, start)
        return sid

    def update_session_identity(self, session_id: int, *, instance: str, game_dir: str | None,
                                launcher: str | None, mc_version: str | None, loader: str | None,
                                loader_version: str | None) -> None:
        """Instance enfin identifiée (dossier ajouté à la main) pour une session ouverte."""
        with self.tx():
            self.db.execute(
                'UPDATE sessions SET instance = ?, game_dir = ?, launcher = ?, mc_version = ?, '
                'loader = ?, loader_version = ? WHERE id = ? AND "end" IS NULL',
                (instance, game_dir, launcher, mc_version, loader, loader_version, session_id))

    def close_session(self, session_id: int, end: float) -> None:
        """Ferme le segment ouvert et la session à `end` (jamais avant leur début)."""
        with self.tx():
            self.db.execute(
                'UPDATE segments SET "end" = MAX(start, ?) WHERE session_id = ? AND "end" IS NULL',
                (end, session_id))
            self.db.execute(
                'UPDATE sessions SET "end" = MAX(start, ?), heartbeat = MAX(heartbeat, MAX(start, ?)) '
                'WHERE id = ? AND "end" IS NULL',
                (end, end, session_id))

    def heartbeat(self, session_ids: Iterable[int], now: float) -> None:
        ids = list(session_ids)
        if not ids:
            return
        with self.tx():
            self.db.executemany('UPDATE sessions SET heartbeat = ? WHERE id = ? AND "end" IS NULL',
                                [(now, sid) for sid in ids])

    def open_sessions(self) -> list[Session]:
        rows = self.db.execute(
            f'SELECT {_SESSION_COLS} FROM sessions WHERE "end" IS NULL ORDER BY start').fetchall()
        return [Session(*r) for r in rows]

    def get_session(self, session_id: int) -> Session | None:
        row = self.db.execute(f"SELECT {_SESSION_COLS} FROM sessions WHERE id = ?",
                              (session_id,)).fetchone()
        return Session(*row) if row else None

    def last_end_for_process(self, pid: int, proc_ctime: float) -> float | None:
        """Fin de la dernière session déjà enregistrée pour ce processus (évite les chevauchements)."""
        row = self.db.execute(
            'SELECT MAX("end") FROM sessions WHERE pid = ? AND proc_ctime = ?',
            (pid, proc_ctime)).fetchone()
        return row[0] if row else None

    def session_ranges(self) -> list[tuple[str | None, float, float, int]]:
        """(game_dir, début, fin ou dernier heartbeat, ouverte 0/1) de toutes les sessions."""
        return self.db.execute(
            'SELECT game_dir, start, COALESCE("end", heartbeat), "end" IS NULL FROM sessions').fetchall()

    def add_imported_session(self, *, import_key: str, start: float, end: float, instance: str,
                             game_dir: str | None, launcher: str | None, mc_version: str | None,
                             loader: str | None, loader_version: str | None,
                             segments: Iterable[tuple[str, str | None, str | None, int | None, float, float]]
                             ) -> int | None:
        """Session importée (fermée) et ses segments (state, server, world, afk, start, end).
        None si `import_key` existe déjà."""
        with self.tx():
            cur = self.db.execute(
                "INSERT OR IGNORE INTO sessions (pid, proc_ctime, start, \"end\", heartbeat, instance, "
                "game_dir, launcher, mc_version, loader, loader_version, source, import_key) "
                "VALUES (NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'import', ?)",
                (start, end, end, instance, game_dir, launcher, mc_version, loader, loader_version,
                 import_key))
            if cur.rowcount == 0:
                return None
            sid = cur.lastrowid
            for state, server, world, afk, a, b in segments:
                seg = self._insert_segment(sid, state, server, world, afk, a)  # type: ignore[arg-type]
                self.db.execute('UPDATE segments SET "end" = ? WHERE id = ?', (b, seg))
        return sid

    def has_import_files(self) -> bool:
        try:
            return self.db.execute("SELECT 1 FROM import_files LIMIT 1").fetchone() is not None
        except sqlite3.OperationalError:   # base v1 ouverte en lecture seule
            return False

    def import_files(self, dir_key: str) -> dict[str, tuple[int, float, str, float]]:
        """name -> (size, mtime, status, seen_at) des fichiers déjà examinés de ce dossier."""
        try:
            rows = self.db.execute("SELECT name, size, mtime, status, seen_at FROM import_files "
                                   "WHERE dir_key = ?", (dir_key,)).fetchall()
        except sqlite3.OperationalError:
            return {}
        return {r[0]: (r[1], r[2], r[3], r[4]) for r in rows}

    def record_import_file(self, *, dir_key: str, name: str, size: int, mtime: float, status: str,
                           start: float | None, end: float | None, now: float) -> None:
        with self.tx():
            self.db.execute(
                'INSERT OR REPLACE INTO import_files (dir_key, name, size, mtime, status, start, "end", '
                "seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (dir_key, name, size, mtime, status, start, end, now))

    def backup(self, dest: Path | str) -> Path:
        """Copie cohérente de la base (API de sauvegarde SQLite, sûre pendant l'écriture). En cas d'échec
        (disque plein…), la copie partielle est supprimée et l'erreur remonte (pas d'import sans sauvegarde)."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        try:
            out = sqlite3.connect(str(tmp))
            try:
                self.db.backup(out)
            finally:
                out.close()
            tmp.replace(dest)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        return dest

    def recent_sessions(self, limit: int = 20) -> list[Session]:
        rows = self.db.execute(
            f"SELECT {_SESSION_COLS} FROM sessions ORDER BY start DESC LIMIT ?", (limit,)).fetchall()
        return [Session(*r) for r in rows]

    # --- segments ---------------------------------------------------------------

    def _insert_segment(self, session_id: int, state: str, server: str | None,
                        world: str | None, afk: int | None, start: float) -> int:
        if state not in STATES:
            raise ValueError(f"état inconnu : {state}")
        cur = self.db.execute(
            "INSERT INTO segments (session_id, state, server, world, afk, start) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, state, server, world, afk, start))
        return cur.lastrowid  # type: ignore[return-value]

    def open_segment(self, session_id: int) -> Segment | None:
        row = self.db.execute(
            f'SELECT {_SEGMENT_COLS} FROM segments WHERE session_id = ? AND "end" IS NULL '
            "ORDER BY start DESC LIMIT 1", (session_id,)).fetchone()
        return Segment(*row) if row else None

    def new_segment(self, session_id: int, at: float, *, state: str, server: str | None = None,
                    world: str | None = None, afk: int | None = 0) -> int:
        """Ferme le segment ouvert à `at` et en ouvre un nouveau (changement d'état ou d'AFK)."""
        with self.tx():
            self.db.execute(
                'UPDATE segments SET "end" = MAX(start, ?) WHERE session_id = ? AND "end" IS NULL',
                (at, session_id))
            return self._insert_segment(session_id, state, server, world, afk, at)

    def update_open_segment(self, session_id: int, state: str, server: str | None,
                            world: str | None, afk: int | None) -> None:
        """Modifie le segment ouvert sur place (changement non datable après son début)."""
        if state not in STATES:
            raise ValueError(f"état inconnu : {state}")
        with self.tx():
            self.db.execute(
                'UPDATE segments SET state = ?, server = ?, world = ?, afk = ? '
                'WHERE session_id = ? AND "end" IS NULL', (state, server, world, afk, session_id))

    def split_segment(self, session_id: int, end: float, restart: float) -> int | None:
        """Trou dans le suivi (veille) : ferme le segment ouvert à `end` et en rouvre un
        identique à `restart`. Le temps entre les deux n'est compté nulle part."""
        with self.tx():
            seg = self.open_segment(session_id)
            if seg is None:
                return None
            self.db.execute('UPDATE segments SET "end" = MAX(start, ?) WHERE id = ?', (end, seg.id))
            return self._insert_segment(session_id, seg.state, seg.server, seg.world, seg.afk,
                                        max(restart, end))

    def segments(self, session_id: int) -> list[Segment]:
        rows = self.db.execute(
            f"SELECT {_SEGMENT_COLS} FROM segments WHERE session_id = ? ORDER BY start, id",
            (session_id,)).fetchall()
        return [Segment(*r) for r in rows]

    def tracked_seconds(self, session_id: int, now: float | None = None) -> float:
        """Somme des segments (un segment ouvert compte jusqu'au heartbeat, ou `now`)."""
        sess = self.get_session(session_id)
        if sess is None:
            return 0.0
        upto = now if (now is not None and sess.end is None) else sess.heartbeat
        total = 0.0
        for seg in self.segments(session_id):
            end = seg.end if seg.end is not None else upto
            total += max(0.0, end - seg.start)
        return total

    # --- réparation au démarrage -----------------------------------------------

    def repair(self, alive: set[tuple[int, float]], now: float, gap: float) -> list[Session]:
        """À appeler au démarrage du tracker, avec les processus Minecraft vivants.

        - session ouverte dont le processus n'existe plus -> fermée à son dernier heartbeat ;
        - processus toujours là -> la session continue ; si le dernier heartbeat date de plus
          de `gap` secondes, le segment est fermé au heartbeat et un nouveau commence à `now`.
        Renvoie les sessions reprises.
        """
        resumed: list[Session] = []
        for sess in self.open_sessions():
            if sess.source == "live" and sess.proc_key in alive:
                if now - sess.heartbeat > gap:
                    self.split_segment(sess.id, sess.heartbeat, now)
                    log.info("Session %s reprise après un trou de %.0f s", sess.id, now - sess.heartbeat)
                else:
                    log.info("Session %s reprise", sess.id)
                resumed.append(sess)
            else:
                self.close_session(sess.id, sess.heartbeat)
                log.info("Session %s (%s) fermée à son dernier heartbeat", sess.id, sess.instance)
        return resumed


class _Tx:
    """Transaction réentrante : seule la plus externe fait BEGIN/COMMIT."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.outer = False

    def __enter__(self) -> sqlite3.Connection:
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
            self.outer = True
        return self.db

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self.outer:
            return
        if exc_type is None:
            self.db.execute("COMMIT")
        else:
            self.db.execute("ROLLBACK")
