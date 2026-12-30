"""Lignes de `latest.log` -> événements. Fonction PURE, partagée par le suivi live et l'import.

Format d'une ligne : `[HH:MM:SS] [thread/LEVEL]: message`, sans date. Les regex de la config
(`[logs.events]`) sont appliquées sur ce qui suit l'heure, par exemple
`[Render thread/INFO]: Connecting to 2b2t.org, 25565`.

Le parseur ne capture que ce dont le suivi a besoin (serveur, port, monde, version) : jamais le
pseudo du joueur ni le contenu du chat.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

log = logging.getLogger("mctracker.logparser")

# Ordre d'évaluation : le premier événement dont une regex correspond gagne
# (`transfer` doit passer avant `disconnect`).
EVENT_KINDS = (
    "launch",        # Loading Minecraft X with Fabric Loader Y / OptiFine
    "solo_start",    # Starting integrated minecraft server
    "solo_world",    # ...ServerLevel[<monde>]...  (nom du monde solo)
    "solo_stop",     # Stopping server
    "connect",       # Connecting to <host>, <port>
    "transfer",      # Client disconnected with reason: Transferred to another server
    "disconnect",    # Client disconnected with reason: ...
    "queue_start",   # [CHAT] Queued for server 2b2t. / You are already queued...
    "queue_end",     # [CHAT] Connected to the server.
    "join",          # Loaded N advancements / ligne de chat : preuve de connexion (import)
    "game_stop",     # Stopping!
)

_LINE_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})(?:[.,]\d+)?\] (.*)$")


@dataclass(frozen=True)
class LogEvent:
    kind: str
    tod: int                                 # secondes depuis minuit (heure locale du log)
    data: dict[str, str] = field(default_factory=dict, compare=False)


def line_tod(line: str) -> int | None:
    """Heure d'une ligne (secondes depuis minuit), None pour une ligne sans heure."""
    m = _LINE_RE.match(line)
    if not m:
        return None
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])


def line_body(line: str) -> str | None:
    """Ce qui suit l'heure (`[thread/LEVEL]: message`), None pour une ligne sans heure."""
    m = _LINE_RE.match(line.rstrip("\r\n"))
    return m[4] if m else None


class LogParser:
    def __init__(self, events_cfg: dict[str, Any]):
        unknown = set(events_cfg) - set(EVENT_KINDS)
        if unknown:
            log.warning("Événements inconnus dans [logs.events] ignorés : %s", ", ".join(sorted(unknown)))
        self.rules: list[tuple[str, re.Pattern[str]]] = []
        for kind in EVENT_KINDS:
            patterns = events_cfg.get(kind, [])
            if isinstance(patterns, str):
                patterns = [patterns]
            for pat in patterns:
                self.rules.append((kind, re.compile(pat)))

    def parse_line(self, line: str) -> LogEvent | None:
        m = _LINE_RE.match(line.rstrip("\r\n"))
        if not m:
            return None  # ligne de continuation (stack trace…) ou vide
        h, mi, s, rest = int(m[1]), int(m[2]), int(m[3]), m[4]
        for kind, rx in self.rules:
            mm = rx.search(rest)
            if mm:
                data = {k: v for k, v in mm.groupdict().items() if v is not None}
                return LogEvent(kind, h * 3600 + mi * 60 + s, data)
        return None

    def parse(self, lines: Iterable[str]) -> Iterator[LogEvent]:
        for line in lines:
            ev = self.parse_line(line)
            if ev is not None:
                yield ev


class Timeline:
    """Convertit les heures du log (HH:MM:SS locales) en epoch, en gérant minuit.

    Chaque heure est placée au premier instant >= (précédent - 1 h) : une heure qui « recule »
    de plus d'une heure veut dire qu'on a passé minuit. `ref` = instant de référence (création
    du processus en live, minuit de la date du fichier pour l'import).
    """

    SLACK = 3600.0
    AMBIGUOUS_SLACK = 120.0

    def __init__(self, ref: float):
        self.last = float(ref)

    def resolve(self, tod: int) -> float:
        floor = self.last - self.SLACK
        day = dt.datetime.fromtimestamp(floor).date()
        t = dt.time(tod // 3600, (tod // 60) % 60, tod % 60)
        cand = self._at(day, t)
        while cand < floor:
            day += dt.timedelta(days=1)
            cand = self._at(day, t)
        self.last = max(self.last, cand)
        return cand

    def _at(self, day: dt.date, t: dt.time) -> float:
        """Instant de `day` à l'heure `t`. Heure en double (passage à l'heure d'hiver : 02:00-03:00 deux
        fois) : la 2e occurrence si la 1re est nettement avant la dernière heure vue (le log avance)."""
        first = dt.datetime.combine(day, t).timestamp()
        second = dt.datetime.combine(day, t).replace(fold=1).timestamp()
        if second > first and first < self.last - self.AMBIGUOUS_SLACK <= second:
            return second
        return first
