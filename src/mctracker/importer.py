"""Import de l'historique : anciens logs (`logs/AAAA-MM-JJ-N.log.gz`, `latest.log` d'un jeu
fermé) -> sessions `source = 'import'`.

Constats sur les vrais logs (à respecter) :
- un fichier = les lignes d'UNE journée : log4j coupe `latest.log` au lancement du jeu ET au
  premier message après minuit. Le nom porte la date des lignes. Une partie qui passe minuit
  est donc répartie sur plusieurs fichiers : un fichier dont la première ligne n'est pas une
  ligne de lancement (`[import] boot_lines`) est la suite du précédent. On rejoue ces fichiers
  à la suite (même machine à états, même session) ;
- un `Connecting to` n'est compté que s'il est suivi d'une preuve de connexion (`join` :
  « Loaded N advancements », chat, message de file) : les rafales de reconnexion ratées ne
  laissent sinon aucune trace ;
- des heures sans aucune ligne, jeu ouvert (jeu laissé ouvert, PC en veille) : au-delà de
  `silence_minutes`, ce temps est marqué AFK (ou retiré, ou gardé, selon `silence`) ;
- quelques `.log.gz` sont corrompus : on garde ce qui se lit.

Jamais de double comptage : on retire de chaque partie importée les périodes déjà couvertes
par une session (live ou importée) du même gameDir. Une partie suivie en live n'est donc pas
réimportée, mais ce qui manque (tracker planté ou arrêté en cours de partie, autostart
désactivé) est rattrapé.

AFK : inconnu (NULL) pour le temps importé, sauf les silences (1).
"""
from __future__ import annotations

import bisect
import datetime as dt
import os
import logging
import re
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import paths
from .discovery import InstanceResolver, discover, norm
from .logparser import LogParser, Timeline, line_body, line_tod
from .state import Status, StateMachine
from .store import Store

log = logging.getLogger("mctracker.importer")

_GZ_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-(\d+)\.log\.gz$")
LATEST = "latest.log"
SETTLE = 120.0        # s : fichier modifié il y a moins que ça -> peut-être en cours d'écriture
MARGIN = 30.0         # s : marge autour des sessions existantes (décalage processus / log)
MIN_PIECE = 60.0      # s : morceau importé plus court -> ignoré
KEEP_BACKUPS = 10
# Fichiers marqués illisibles avant la récupération partielle des .gz abîmés : relus une fois.
SALVAGE_SINCE = 1794158400.0   # 2026-11-08 18:20 (heure de Paris)

Seg = tuple[str, "str | None", "str | None", "int | None", float, float]  # state, server, world, afk, a, b


@dataclass(frozen=True)
class LogFile:
    game_dir: str
    path: Path
    name: str
    size: int
    mtime: float
    day: dt.date | None          # date du nom ; None = latest.log

    @property
    def order(self) -> tuple:
        if self.day is None:
            return (dt.date.max, 0)
        m = _GZ_RE.match(self.name)
        return (self.day, int(m[4]) if m else 0)


@dataclass
class _Read:
    file: LogFile
    lines: list[str]
    error: str | None
    first_body: str | None
    day: dt.date | None = None   # date des lignes


@dataclass
class NewSession:
    game_dir: str
    instance: str
    launcher: str
    mc_version: str | None
    loader: str | None
    loader_version: str | None
    start: float
    end: float
    segments: list[Seg]
    import_key: str
    files: list[str]


@dataclass
class FileResult:
    file: LogFile
    status: str                  # imported | covered | empty | unreadable
    start: float | None = None
    end: float | None = None
    error: str | None = None


@dataclass
class Plan:
    sessions: list[NewSession] = field(default_factory=list)
    files: list[FileResult] = field(default_factory=list)
    known: int = 0               # fichiers déjà examinés, ignorés
    waiting: int = 0             # fichiers trop récents / jeu en cours, pour plus tard
    dirs: int = 0

    @property
    def silence(self) -> float:
        return sum(b - a for s in self.sessions for (_, _, _, afk, a, b) in s.segments if afk == 1)


# --- intervalles ------------------------------------------------------------------------

def subtract(lo: float, hi: float, holes: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """[lo, hi] privé des intervalles `holes`."""
    out: list[tuple[float, float]] = []
    cur = lo
    for a, b in sorted(holes):
        if b <= cur or a >= hi:
            continue
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
        if cur >= hi:
            break
    if cur < hi:
        out.append((cur, hi))
    return out


def clip(segments: Iterable[Seg], lo: float, hi: float) -> list[Seg]:
    out: list[Seg] = []
    for st, srv, w, afk, a, b in segments:
        a2, b2 = max(a, lo), min(b, hi)
        if b2 > a2:
            out.append((st, srv, w, afk, a2, b2))
    return out


def merge(segments: Iterable[Seg]) -> list[Seg]:
    out: list[Seg] = []
    for seg in segments:
        if out and out[-1][:4] == seg[:4] and out[-1][5] >= seg[4]:
            out[-1] = (*seg[:4], out[-1][4], max(out[-1][5], seg[5]))
        else:
            out.append(seg)
    return out


# --- fichiers ---------------------------------------------------------------------------

def find_files(game_dir: str) -> list[LogFile]:
    logs = Path(game_dir) / "logs"
    out: list[LogFile] = []
    try:
        entries = list(os.scandir(logs))      # taille / date / « lien ? » viennent de la liste (pas de stat en plus)
    except OSError:
        return []
    for e in entries:
        m = _GZ_RE.match(e.name)
        if not m and e.name != LATEST:
            continue
        try:
            if e.is_symlink():      # jamais de lien : un log ne doit pas rediriger vers un autre fichier
                continue
            st = e.stat()
            day = dt.date(int(m[1]), int(m[2]), int(m[3])) if m else None
        except (OSError, ValueError):
            continue
        out.append(LogFile(game_dir, logs / e.name, e.name, st.st_size, st.st_mtime, day))
    return sorted(out, key=lambda f: f.order)


MAX_LOG_BYTES = 512 * 1024 * 1024    # un log (décompressé) plus gros est tronqué : protège contre une « bombe gzip »
GZ_CHUNK = 1024      # octets compressés donnés à zlib à la fois (récupération fine)


def _gunzip_salvage(raw: bytes) -> tuple[bytes, str | None]:
    """Décompresse un gzip morceau par morceau et garde tout ce qui est décodé avant une
    erreur (fichier tronqué, octets abîmés). Gère plusieurs membres gzip à la suite."""
    out: list[bytes] = []
    total = 0
    data = raw
    while data:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        pos = 0
        try:
            while pos < len(data) and not d.eof:
                out.append(d.decompress(data[pos:pos + GZ_CHUNK]))
                pos += GZ_CHUNK
                total += len(out[-1])
                if total > MAX_LOG_BYTES:
                    return b"".join(out), "fichier décompressé trop volumineux"

            out.append(d.flush())
        except zlib.error as exc:
            return b"".join(out), f"gzip corrompu ({exc})"
        if not d.eof:
            return b"".join(out), "gzip tronqué"
        data = d.unused_data
        if not data.startswith(b"\x1f\x8b"):  # bourrage ou octets parasites après la fin
            break
    return b"".join(out), None


def read_lines(path: Path) -> tuple[list[str], str | None]:
    """Lignes du fichier ; s'il est abîmé, toutes les lignes complètes lisibles avant l'erreur."""
    try:
        if path.stat().st_size > MAX_LOG_BYTES:
            return [], "fichier trop volumineux"
        raw = path.read_bytes()
    except OSError as exc:
        return [], f"{type(exc).__name__}: {exc}"
    error = None
    if path.suffix == ".gz":
        raw, error = _gunzip_salvage(raw)
        if error and b"\n" in raw:
            raw = raw[:raw.rindex(b"\n") + 1]   # dernière ligne coupée : écartée
        elif error:
            raw = b""
    text = raw.decode("utf-8", errors="replace")
    return text.splitlines(), error


def local_midnight(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time.min).timestamp()


# --- import -----------------------------------------------------------------------------

class Importer:
    def __init__(self, cfg: dict[str, Any], resolver: InstanceResolver | None = None,
                 clock=time.time):
        self.cfg = cfg
        imp = cfg.get("import", {})
        self.parser = LogParser(cfg.get("logs", {}).get("events", {}))
        self.resolver = resolver or InstanceResolver(cfg)
        self.clock = clock
        self.auto = bool(imp.get("auto", True))
        self.silence = float(imp.get("silence_minutes", 60)) * 60
        self.silence_mode = imp.get("silence", "afk")
        if self.silence_mode not in ("afk", "hole", "count"):
            log.warning('[import] silence = "%s" inconnu, "afk" utilisé', self.silence_mode)
            self.silence_mode = "afk"
        self.confirm_timeout = float(imp.get("confirm_timeout", 120))
        self.boot = [re.compile(p) for p in imp.get("boot_lines", ["^\\[main/"])]

    # --- dossiers -------------------------------------------------------------------

    def game_dirs(self, store: Store) -> list[str]:
        """Instances découvertes + gameDirs déjà vus dans la base."""
        dirs: dict[str, str] = {}
        for inst in discover(self.cfg, self.resolver):
            dirs.setdefault(inst.key, inst.game_dir)
        for gd, *_ in store.session_ranges():
            if gd:
                dirs.setdefault(norm(gd), gd)
        return list(dirs.values())

    # --- plan -----------------------------------------------------------------------

    def plan(self, store: Store, now: float | None = None) -> Plan:
        """Ce qu'il faudrait importer (rien n'est écrit)."""
        now = self.clock() if now is None else now
        plan = Plan()
        by_dir: dict[str, list[tuple[float, float]]] = {}     # une seule normalisation par session
        open_dirs: set[str] = set()
        for g, a, b, o in store.session_ranges():
            if g:
                k = norm(g)
                by_dir.setdefault(k, []).append((a - MARGIN, b + MARGIN))
                if o:
                    open_dirs.add(k)
        for gd in self.game_dirs(store):
            key = norm(gd)
            files = find_files(gd)
            if not files:
                continue
            plan.dirs += 1
            self._plan_dir(plan, store, gd, key, files, by_dir.get(key, []), key in open_dirs, now)
        return plan

    def _plan_dir(self, plan: Plan, store: Store, gd: str, key: str, files: list[LogFile],
                  covered: list[tuple[float, float]], running: bool, now: float) -> None:
        seen = store.import_files(key)
        new: list[int] = []
        for i, f in enumerate(files):
            row = seen.get(f.name)
            retry = row is not None and row[2] == "unreadable" and row[3] < SALVAGE_SINCE
            if row is not None and row[0] == f.size and abs(row[1] - f.mtime) < 1 and not retry:
                plan.known += 1
            elif now - f.mtime < SETTLE or (f.name == LATEST and running):
                plan.waiting += 1          # en cours d'écriture, ou jeu en cours : plus tard
            else:
                new.append(i)
        if not new:
            return
        cache: dict[int, _Read] = {}

        def get(i: int) -> _Read:
            if i not in cache:
                cache[i] = self._read(files[i])
            return cache[i]

        # Parties (chaînes de fichiers) qui contiennent au moins un nouveau fichier
        chains: list[list[int]] = []
        done: set[int] = set()
        for i in new:
            if i in done:
                continue
            start = i
            while start > 0 and self._continues(get(start), get(start - 1)):
                start -= 1
            chain = [start]
            j = start + 1
            while j < len(files) and (j in new or j in cache) and self._continues(get(j), get(j - 1)):
                chain.append(j)
                j += 1
            chains.append(chain)
            done.update(chain)
        for chain in chains:
            self._plan_chain(plan, gd, key, [get(i) for i in chain], set(chain) & set(new), chain,
                             covered)

    def _read(self, f: LogFile) -> _Read:
        lines, error = read_lines(f.path)
        if error:
            log.warning("%s : fichier abîmé (%s), %d ligne(s) lisible(s)", f.path, error, len(lines))
        first = next((b for b in map(line_body, lines) if b is not None), None)
        r = _Read(f, lines, error, first, f.day)
        if f.day is None:
            r.day = self._latest_day(r)
        return r

    @staticmethod
    def _latest_day(r: _Read) -> dt.date:
        """latest.log n'a pas de date : celle de sa dernière écriture, sauf si sa première
        ligne est plus tardive dans la journée (contenu commencé la veille)."""
        last = dt.datetime.fromtimestamp(r.file.mtime)
        first = next((t for t in map(line_tod, r.lines) if t is not None), None)
        tod = last.hour * 3600 + last.minute * 60 + last.second
        if first is not None and first > tod + 300:
            return last.date() - dt.timedelta(days=1)
        return last.date()

    def _is_boot(self, body: str | None) -> bool:
        return body is not None and any(rx.search(body) for rx in self.boot)

    def _continues(self, cur: _Read, prev: _Read) -> bool:
        """`cur` est-il la suite (coupure de minuit) de la partie de `prev` ?"""
        if cur.first_body is None or prev.first_body is None or self._is_boot(cur.first_body):
            return False
        if cur.day is None or prev.day is None:
            return False
        return 0 < (cur.day - prev.day).days <= 2

    # --- une partie -----------------------------------------------------------------

    def replay(self, reads: list[_Read]) -> tuple[list[Seg], dict[str, str], float | None, float | None,
                                                   list[tuple[float, float, int]]]:
        """Rejoue une partie : (segments, infos de lancement, début, fin, plage de chaque
        fichier (début, fin, index))."""
        sm = StateMachine(log_confirm=True)
        changes: list[tuple[float, Status]] = []
        meta: dict[str, str] = {}
        times: list[float] = []
        spans: list[tuple[float, float, int]] = []
        last = float("-inf")
        for idx, r in enumerate(reads):
            assert r.day is not None
            tl = Timeline(local_midnight(r.day) + Timeline.SLACK)
            f_first = None
            for line in r.lines:
                tod = line_tod(line)
                if tod is None:
                    continue
                at = max(tl.resolve(tod), last)
                last = at
                times.append(at)
                f_first = at if f_first is None else f_first
                for c in sm.expire(at, self.confirm_timeout):
                    changes.append((c.at, c.status))
                ev = self.parser.parse_line(line)
                if ev is None:
                    continue
                if ev.kind == "launch" and not meta:
                    meta = dict(ev.data)
                for c in sm.feed(ev.kind, ev.data, at):
                    changes.append((c.at, c.status))
            if f_first is not None:
                spans.append((f_first, last, idx))
        if not times:
            return [], meta, None, None, spans
        start, end = times[0], times[-1]
        segs = self._segments(changes, start, end)
        if self.silence_mode != "count":
            gaps = [(a, b) for a, b in zip(times, times[1:]) if b - a > self.silence]
            segs = self._silences(segs, gaps)
        return merge(segs), meta, start, end, spans

    @staticmethod
    def _segments(changes: list[tuple[float, Status]], start: float, end: float) -> list[Seg]:
        segs: list[Seg] = []
        cur, t0 = Status(), start
        for at, st in sorted(changes, key=lambda c: c[0]):
            at = min(max(at, start), end)
            if (st.state, st.server) == (cur.state, cur.server) and cur.world is None:
                cur = st                       # seul le nom du monde arrive : rétroactif
                continue
            if at > t0:
                segs.append((cur.state, cur.server, cur.world, None, t0, at))
                t0 = at
            cur = st
        if end > t0 or not segs:
            segs.append((cur.state, cur.server, cur.world, None, t0, end))
        return segs

    def _silences(self, segs: list[Seg], gaps: list[tuple[float, float]]) -> list[Seg]:
        out: list[Seg] = []
        for st, srv, w, _, a, b in segs:
            inside = [(max(ga, a), min(gb, b)) for ga, gb in gaps if gb > a and ga < b]
            for pa, pb in subtract(a, b, inside):
                out.append((st, srv, w, None, pa, pb))
            if self.silence_mode == "afk":
                out += [(st, srv, w, 1, pa, pb) for pa, pb in inside if pb > pa]
        return sorted(out, key=lambda s: s[4])

    def _plan_chain(self, plan: Plan, gd: str, key: str, reads: list[_Read], new: set[int],
                    chain: list[int], covered: list[tuple[float, float]]) -> None:
        segs, meta, start, end, spans = self.replay(reads)
        span_of = {chain[idx]: (a, b) for a, b, idx in spans}
        pieces = [] if start is None else [
            (a, b) for a, b in subtract(start, end, covered) if b - a >= MIN_PIECE]  # type: ignore[arg-type]
        if pieces:
            inst = self.resolver.identify_logged(gd, meta.get("mc"), meta.get("loader"),
                                                 meta.get("loader_version"))
            loader = (meta.get("loader") or "").lower() or None
            for a, b in pieces:
                files = [reads[k].file.name for k, i in enumerate(chain)
                         if i in span_of and span_of[i][1] >= a and span_of[i][0] <= b]
                plan.sessions.append(NewSession(
                    game_dir=gd, instance=inst.name, launcher=inst.launcher,
                    mc_version=meta.get("mc"), loader=loader, loader_version=meta.get("loader_version"),
                    start=a, end=b, segments=merge(clip(segs, a, b)),
                    import_key=f"{key}|{files[0] if files else reads[0].file.name}|{int(a)}",
                    files=files))
            covered.extend(pieces)     # les parties suivantes de ce dossier ne les recouvrent pas
        for k, i in enumerate(chain):
            if i not in new:
                continue
            r = reads[k]
            if i not in span_of:
                status = "unreadable" if r.error else "empty"
                plan.files.append(FileResult(r.file, status, error=r.error))
                continue
            a, b = span_of[i]
            hit = any(pb >= a and pa <= b for pa, pb in pieces)
            plan.files.append(FileResult(r.file, "imported" if hit else "covered", a, b, r.error))

    # --- écriture -------------------------------------------------------------------

    def apply(self, store: Store, plan: Plan, now: float | None = None) -> int:
        """Écrit le plan. Revérifie le chevauchement dans la transaction (un tracker qui
        importe en même temps ne crée pas de doublon). Renvoie le nombre de sessions créées."""
        now = self.clock() if now is None else now
        added = 0
        with store.tx():
            cover = _Coverage(store.session_ranges())
            for s in plan.sessions:
                key = norm(s.game_dir)
                if cover.hit(key, s.start + MARGIN, s.end - MARGIN):
                    log.info("Import : session %s déjà couverte, ignorée", s.import_key)
                    continue
                sid = store.add_imported_session(
                    import_key=s.import_key, start=s.start, end=s.end, instance=s.instance,
                    game_dir=s.game_dir, launcher=s.launcher, mc_version=s.mc_version,
                    loader=s.loader, loader_version=s.loader_version, segments=s.segments)
                if sid is not None:
                    added += 1
                    cover.add(key, s.start, s.end)
            for fr in plan.files:
                store.record_import_file(dir_key=norm(fr.file.game_dir), name=fr.file.name,
                                         size=fr.file.size, mtime=fr.file.mtime, status=fr.status,
                                         start=fr.start, end=fr.end, now=now)
        return added


class _Coverage:
    """Périodes déjà couvertes par une session, par dossier de jeu : « une session chevauche-t-elle
    [lo, hi] ? » en O(log n) (début trié + fin maximale cumulée) au lieu de parcourir toutes les
    sessions de la base pour chaque session à importer (voir docs/PERF.md)."""

    def __init__(self, ranges: Iterable[tuple[str | None, float, float, int]]):
        groups: dict[str, list[tuple[float, float]]] = {}
        for g, a, b, _ in ranges:
            if g:
                groups.setdefault(norm(g), []).append((a, b))
        self._starts: dict[str, list[float]] = {}
        self._max_end: dict[str, list[float]] = {}
        for key, items in groups.items():
            items.sort()
            self._starts[key] = [a for a, _ in items]
            run, best = [], float("-inf")
            for _, b in items:
                best = max(best, b)
                run.append(best)
            self._max_end[key] = run
        self._fresh: dict[str, list[tuple[float, float]]] = {}      # ajoutées pendant cette écriture

    def hit(self, key: str, lo: float, hi: float) -> bool:
        """Existe-t-il une période (a, b) avec a < hi et b > lo ?"""
        starts = self._starts.get(key)
        if starts:
            i = bisect.bisect_left(starts, hi)          # indices < i : a < hi
            if i and self._max_end[key][i - 1] > lo:
                return True
        return any(a < hi and b > lo for a, b in self._fresh.get(key, ()))

    def add(self, key: str, a: float, b: float) -> None:
        self._fresh.setdefault(key, []).append((a, b))


# --- sauvegarde, import auto ----------------------------------------------------------------

def backup(store: Store, reason: str = "avant-import") -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = store.backup(paths.backup_dir() / f"mctracker-{stamp}-{reason}.sqlite3")
    olds = sorted(paths.backup_dir().glob("mctracker-*.sqlite3"))
    for old in olds[:-KEEP_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass
    return dest


def auto_import(store: Store, importer: Importer) -> int:
    """Import automatique (tracker) : seulement après un premier `mctracker import` manuel,
    sauvegarde avant d'ajouter des sessions. Renvoie le nombre de sessions ajoutées."""
    if not importer.auto:
        return 0
    if not store.has_import_files():
        log.info("Import auto inactif tant que `mctracker import` n'a pas été lancé une fois")
        return 0
    t0 = time.perf_counter()
    plan = importer.plan(store)
    if not plan.files:
        return 0
    if plan.sessions:
        dest = backup(store)
        log.info("Import auto : sauvegarde %s", dest)
    added = importer.apply(store, plan)
    log.info("Import auto : %d fichier(s) examiné(s), %d session(s) ajoutée(s) en %.1f s",
             len(plan.files), added, time.perf_counter() - t0)
    return added
