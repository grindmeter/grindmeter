"""Agrégations communes à la CLI `mctime` et au dashboard.

Vocabulaire :
- **temps de jeu** = SOLO + MULTI. Le temps AFK de ces états n'y entre que si `include_afk`.
  Un AFK inconnu (NULL : imports, jeu lancé avant le tracker) compte comme joué ;
- **file** (QUEUE) et **menus** (MENU) sont toujours à part ;
- **jeu lancé** = tout le temps de processus suivi (somme de tous les segments).

Un segment ouvert compte jusqu'au dernier heartbeat de sa session (dernière preuve).
Les tranches sont découpées aux minuits locaux pour les vues par jour.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import Callable, Hashable, Iterable, TypeVar

from .store import Store

log = logging.getLogger("mctracker.stats")

SOLO, MULTI, QUEUE, MENU = "SOLO", "MULTI", "QUEUE", "MENU"
# « Non détaillé » : jeu suivi sans log (instance inconnue) ; dérivé à la lecture d'un segment
# MENU de session live sans game_dir, rien de spécial en base. Compté dans le temps de jeu (hors AFK).
OTHER = "OTHER"
PLAY = (SOLO, MULTI, OTHER)
ONLINE = (MULTI, QUEUE)

K = TypeVar("K", bound=Hashable)


@dataclass(frozen=True, slots=True)
class Slice:
    session_id: int
    instance: str
    launcher: str | None
    source: str
    state: str
    server: str | None
    world: str | None
    afk: int | None
    start: float
    end: float

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Aliases:
    """Noms affichés (config `[aliases.servers]` / `[aliases.worlds]`) : renommer un serveur,
    fusionner des mondes. Clés insensibles à la casse. Appliqué à la lecture : la base garde
    les noms d'origine (retirer un alias = retour aux noms d'avant)."""
    servers: dict[str, str] = field(default_factory=dict)
    worlds: dict[str, str] = field(default_factory=dict)

    def server(self, name: str | None) -> str | None:
        return self.servers.get(name.casefold(), name) if name else name

    def world(self, name: str | None) -> str | None:
        return self.worlds.get(name.casefold(), name) if name else name


def _alias_table(table: object, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(table, dict):
        log.warning("Config : [aliases.%s] doit être une table nom = \"nom affiché\"", what)
        return out
    for k, v in table.items():
        if isinstance(v, str) and v.strip():
            out[str(k).casefold()] = v.strip()
        else:
            log.warning("Config : alias %s ignoré pour %r (texte attendu)", what, k)
    return out


def aliases_from_cfg(cfg: "dict | None") -> Aliases:
    a = (cfg or {}).get("aliases", {}) or {}
    if not isinstance(a, dict):
        return Aliases()
    return Aliases(servers=_alias_table(a.get("servers", {}), "servers"),
                   worlds=_alias_table(a.get("worlds", {}), "worlds"))


def load(store: Store, since: float | None = None, until: float | None = None,
         aliases: Aliases | None = None) -> list[Slice]:
    """Segments qui chevauchent [since, until), rognés à cet intervalle, noms d'alias appliqués."""
    lo = float("-inf") if since is None else since
    hi = float("inf") if until is None else until
    # Pré-filtre par session (index sessions_end / sessions_start) : une borne basse évite de parcourir
    # tout l'historique. Marge d'un jour ; le filtre exact reste appliqué sur les segments.
    pre = ""
    params: list[float] = [hi if hi != float("inf") else 1e18, lo if lo != float("-inf") else -1e18]
    if lo != float("-inf"):
        pre = ('AND g.session_id IN (SELECT id FROM sessions WHERE "end" > ? OR "end" IS NULL) ')
        params.append(lo - 86400)
    rows = store.db.execute(
        'SELECT s.id, s.instance, s.launcher, s.source, g.state, g.server, g.world, g.afk, g.start, '
        'MAX(g.start, COALESCE(g."end", s."end", s.heartbeat)) AS gend, '
        "(s.game_dir IS NULL AND s.source = 'live') AS nodir "
        "FROM segments g JOIN sessions s ON s.id = g.session_id "
        "WHERE g.start < ? AND MAX(g.start, COALESCE(g.\"end\", s.\"end\", s.heartbeat)) > ? " + pre +
        "ORDER BY s.id, g.start, g.id", params).fetchall()
    alias = aliases is not None and bool(aliases.servers or aliases.worlds)
    out = []
    for r in rows:
        start, end = max(r[8], lo), min(r[9], hi)
        if end > start:
            state, server, world = r[4], r[5], r[6]
            if r[10] and state == MENU:
                state = OTHER
            if alias:
                server, world = aliases.server(server), aliases.world(world)
            out.append(Slice(r[0], r[1], r[2], r[3], state, server, world, r[7], start, end))
    return out


def _match(value: str | None, needle: str | None) -> bool:
    return needle is None or (value is not None and needle.casefold() in value.casefold())


def filter_slices(slices: Iterable[Slice], *, server: str | None = None,
                  instance: str | None = None) -> list[Slice]:
    """Filtre insensible à la casse, par sous-chaîne (« 2b2t » trouve « 2b2t.org »).
    Avec `server`, seuls les segments MULTI/QUEUE de ce serveur restent."""
    return [s for s in slices if _match(s.instance, instance)
            and (server is None or (s.state in ONLINE and _match(s.server, server)))]


def local_midnight(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time.min).timestamp()


@lru_cache(maxsize=8192)
def _next_midnight(day: dt.date) -> float:
    return local_midnight(day + dt.timedelta(days=1))


def day_of(ts: float) -> dt.date:
    return dt.datetime.fromtimestamp(ts).date()


def split_days(slices: Iterable[Slice]) -> list[tuple[dt.date, Slice]]:
    """Découpe chaque tranche aux minuits locaux."""
    out: list[tuple[dt.date, Slice]] = []
    for s in slices:
        start = s.start
        while start < s.end:
            day = day_of(start)
            nxt = _next_midnight(day)
            end = min(s.end, nxt)
            out.append((day, s if (start == s.start and end == s.end) else
                        Slice(s.session_id, s.instance, s.launcher, s.source, s.state, s.server, s.world,
                              s.afk, start, end)))
            start = end
    return out


@dataclass
class Totals:
    by: Counter = field(default_factory=Counter)      # (état, afk 1/0/None) -> secondes
    sessions: set[int] = field(default_factory=set)

    def add(self, s: Slice) -> None:
        self.by[(s.state, s.afk)] += s.seconds
        self.sessions.add(s.session_id)

    def state(self, st: str, include_afk: bool = True) -> float:
        return sum(v for (state, afk), v in self.by.items()
                   if state == st and (include_afk or afk != 1))

    def play(self, include_afk: bool = False) -> float:
        return self.state(SOLO, include_afk) + self.state(MULTI, include_afk) + self.state(OTHER, include_afk)

    @property
    def afk(self) -> float:
        """Temps AFK en jeu (SOLO/MULTI)."""
        return sum(v for (state, afk), v in self.by.items() if state in PLAY and afk == 1)

    @property
    def unknown_afk(self) -> float:
        return sum(v for (state, afk), v in self.by.items() if state in PLAY and afk is None)

    @property
    def queue(self) -> float:
        return self.state(QUEUE)

    @property
    def menu(self) -> float:
        return self.state(MENU)

    @property
    def total(self) -> float:
        return sum(self.by.values())


def totals(slices: Iterable[Slice]) -> Totals:
    t = Totals()
    for s in slices:
        t.add(s)
    return t


def group(slices: Iterable[Slice], key: Callable[[Slice], K | None]) -> dict[K, Totals]:
    out: dict[K, Totals] = defaultdict(Totals)
    for s in slices:
        k = key(s)
        if k is not None:
            out[k].add(s)
    return dict(out)


def per_day(slices: Iterable[Slice]) -> dict[dt.date, Totals]:
    out: dict[dt.date, Totals] = defaultdict(Totals)
    for day, s in split_days(slices):
        out[day].add(s)
    return dict(out)


def per_day_pieces(pieces: Iterable[tuple[dt.date, Slice]]) -> dict[dt.date, Totals]:
    out: dict[dt.date, Totals] = defaultdict(Totals)
    for day, s in pieces:
        out[day].add(s)
    return dict(out)


def per_month(slices: Iterable[Slice]) -> dict[dt.date, Totals]:
    out: dict[dt.date, Totals] = defaultdict(Totals)
    for day, s in split_days(slices):
        out[day.replace(day=1)].add(s)
    return dict(out)


def by_server(slices: Iterable[Slice]) -> dict[str, Totals]:
    return group(slices, lambda s: s.server if s.state in ONLINE else None)


def by_world(slices: Iterable[Slice]) -> dict[str, Totals]:
    return group(slices, lambda s: (s.world or "(monde inconnu)") if s.state == SOLO else None)


def by_instance(slices: Iterable[Slice]) -> dict[str, Totals]:
    return group(slices, lambda s: s.instance)


def visits(slices: Iterable[Slice]) -> Counter:
    """Nombre de connexions par serveur : suites contiguës de segments MULTI/QUEUE du même
    serveur dans une session (un trou de veille ne coupe pas une connexion).
    À appeler sur les tranches NON filtrées (le contexte compte)."""
    out: Counter = Counter()
    prev: tuple[int, str | None] | None = None
    for s in sorted(slices, key=lambda x: (x.session_id, x.start)):
        cur = (s.session_id, s.server if s.state in ONLINE else None)
        if cur[1] is not None and cur != prev:
            out[cur[1]] += 1
        prev = cur
    return out


def played_days(slices: Iterable[Slice], include_afk: bool = False) -> set[dt.date]:
    return {d for d, t in per_day(slices).items() if t.play(include_afk) > 0}


def streak(days: set[dt.date], today: dt.date) -> tuple[int, int]:
    """(série en cours, plus longue série) de jours joués consécutifs.
    La série en cours tient encore si on n'a pas joué aujourd'hui mais hier."""
    longest = run = 0
    prev: dt.date | None = None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == dt.timedelta(days=1) else 1
        longest = max(longest, run)
        prev = d
    current = 0
    d = today if today in days else today - dt.timedelta(days=1)
    while d in days:
        current += 1
        d -= dt.timedelta(days=1)
    return current, longest


# --- résumé de l'historique (sans charger toutes les tranches) -----------------------------

@dataclass(frozen=True)
class HistorySummary:
    server_order: list[str]            # serveurs, du plus au moins joué (file comprise), tout l'historique
    instance_order: list[str]
    launchers: dict[str, str | None]
    first: float | None                # début de la plus ancienne tranche
    played_days: set[dt.date]          # jours avec du temps de jeu (selon filtres / include_afk)


_FROM = ("FROM segments g JOIN sessions s ON s.id = g.session_id "
         "WHERE g.start < :hi AND MIN(MAX(g.start, COALESCE(g.\"end\", s.\"end\", s.heartbeat)), :hi) > g.start ")
_SECS = 'MIN(MAX(g.start, COALESCE(g."end", s."end", s.heartbeat)), :hi) - g.start'


def history_summary(store: Store, until: float, aliases: Aliases | None = None, *,
                    include_afk: bool = False, instance: str | None = None,
                    server: str | None = None) -> HistorySummary:
    """Mêmes résultats que `load(store, None, until)` suivi de by_server / by_instance / played_days,
    mais calculés par SQL (agrégats) : indépendant du nombre de segments en mémoire."""
    db, hi = store.db, until
    amap = aliases is not None and bool(aliases.servers or aliases.worlds)

    def shown(name: str | None) -> str | None:
        return aliases.server(name) if amap and name else name

    srv_total: dict[str, float] = defaultdict(float)
    for name, sec in db.execute(f"SELECT g.server, SUM({_SECS}) {_FROM} AND g.state IN ('MULTI','QUEUE') "
                                "AND g.server IS NOT NULL GROUP BY g.server", {"hi": hi}):
        srv_total[shown(name)] += sec
    inst_total: dict[str, float] = defaultdict(float)
    launchers: dict[str, str | None] = {}
    for name, sec, last_id in db.execute(
            f"SELECT s.instance, SUM({_SECS}), MAX(s.id) {_FROM} GROUP BY s.instance", {"hi": hi}).fetchall():
        inst_total[name] = sec
        launchers[name] = db.execute("SELECT launcher FROM sessions WHERE id = ?", (last_id,)).fetchone()[0]
    first = db.execute(f"SELECT MIN(g.start) {_FROM}", {"hi": hi}).fetchone()[0]

    # jours joués : un (jour de début, jour de fin) distinct par couple, développé ici
    params: dict[str, object] = {"hi": hi}
    where = ""

    def in_list(prefix: str, values: list[str]) -> str:
        for k, v in enumerate(values):
            params[f"{prefix}{k}"] = v
        return ",".join(f":{prefix}{k}" for k in range(len(values))) or "NULL"

    if instance is not None:
        where += f" AND s.instance IN ({in_list('i', [n for n in inst_total if _match(n, instance)])})"
    if server is not None:
        raw = [r[0] for r in db.execute("SELECT DISTINCT server FROM segments WHERE server IS NOT NULL")
               if _match(shown(r[0]), server)]
        where += f" AND g.state IN ('MULTI','QUEUE') AND g.server IN ({in_list('v', raw)})"
    state_cond = ("g.state = 'MULTI'" if server is not None else
                  "(g.state IN ('SOLO','MULTI') OR (g.state = 'MENU' AND s.game_dir IS NULL AND s.source = 'live'))")
    afk_cond = "" if include_afk else " AND (g.afk IS NULL OR g.afk != 1)"
    day_sql = ("SELECT DISTINCT date(g.start, 'unixepoch', 'localtime'), "
               "date(MIN(MAX(g.start, COALESCE(g.\"end\", s.\"end\", s.heartbeat)), :hi) - 0.001, "
               f"'unixepoch', 'localtime') {_FROM} AND {state_cond}{afk_cond}{where}")
    days: set[dt.date] = set()
    for d1, d2 in db.execute(day_sql, params):
        a, b = dt.date.fromisoformat(d1), dt.date.fromisoformat(d2)
        while a <= b:
            days.add(a)
            a += dt.timedelta(days=1)
    return HistorySummary(
        server_order=sorted(srv_total, key=lambda k: (-srv_total[k], k)),
        instance_order=sorted(inst_total, key=lambda k: (-inst_total[k], k)),
        launchers=launchers, first=first, played_days=days)
