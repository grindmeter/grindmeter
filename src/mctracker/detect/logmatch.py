"""Appariement processus <-> `logs/latest.log` des instances connues.

Le log dont la 1re ligne date du lancement du processus (et dont le mtime est postérieur)
donne l'instance, la version de Minecraft et le loader (`Loading Minecraft X with Fabric Loader Y`).
Le log est ouvert, lu, refermé (un handle ouvert bloquerait le renommage par log4j).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from ..discovery import Instance
from ..logparser import LogParser, Timeline, line_tod
from .facts import ProcFacts, mc_from_title

HEAD_LINES = 400               # lignes lues au début de latest.log (la ligne de lancement est tôt)
HEAD_BYTES = 256 * 1024
EARLY = -120.0                 # 1re ligne au plus 2 min AVANT la création du processus (horloges)
LATE = 900.0                   # … et au plus 15 min après (JVM lente, launcher qui patche)
MTIME_SLACK = 5.0


@dataclass(frozen=True)
class LogHead:
    instance: Instance
    path: str
    mtime: float
    first_tod: int | None                    # heure de la 1re ligne datée
    launch: dict[str, str] = field(default_factory=dict)   # mc / loader / loader_version


def read_head(path: Path) -> list[str]:
    """Début du fichier : ouvert, lu, refermé (ne bloque pas log4j)."""
    with open(path, "rb") as fh:
        data = fh.read(HEAD_BYTES)
    return data.decode("utf-8", errors="replace").splitlines()[:HEAD_LINES]


def parse_head(instance: Instance, path: str, mtime: float, lines: Sequence[str],
               parser: LogParser) -> LogHead:
    first = next((t for t in (line_tod(l) for l in lines) if t is not None), None)
    launch: dict[str, str] = {}
    for ev in parser.parse(lines):
        if ev.kind == "launch":
            launch.update(ev.data)
            if "mc" in launch:
                break
    return LogHead(instance, path, mtime, first, launch)


def scan_logs(instances: Iterable[Instance], parser: LogParser,
              not_before: float) -> list[LogHead]:
    """latest.log modifiés depuis `not_before` (le plus ancien java en cours)."""
    heads = []
    for inst in instances:
        path = Path(inst.game_dir) / "logs" / "latest.log"
        try:
            mtime = path.stat().st_mtime
            if mtime < not_before - MTIME_SLACK:
                continue
            lines = read_head(path)
        except OSError:
            continue
        heads.append(parse_head(inst, str(path), mtime, lines, parser))
    return heads


# --- appariement processus <-> log (PUR) ------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    head: LogHead
    delta: float                             # 1re ligne du log - création du processus (s)


def candidates(proc: ProcFacts, heads: Iterable[LogHead]) -> list[Candidate]:
    out = []
    for h in heads:
        if h.first_tod is None or h.mtime < proc.create_time - MTIME_SLACK:
            continue
        # la 1re ligne est placée au 1er instant >= création - 1 h (passage de minuit géré)
        first = Timeline(proc.create_time).resolve(h.first_tod)
        delta = first - proc.create_time
        if EARLY <= delta <= LATE:
            out.append(Candidate(h, delta))
    return sorted(out, key=lambda c: abs(c.delta))


def assign(procs: Sequence[ProcFacts], heads: Sequence[LogHead], *,
           exclusive_only: bool = False) -> dict[int, list[Candidate]]:
    """pid -> candidats triés ; chaque log va au plus à UN processus (le plus proche en temps),
    une version de fenêtre différente de celle du log élimine le candidat.
    `exclusive_only` : seulement le gagnant de chaque processus (0 ou 1 candidat)."""
    pairs = []
    for p in procs:
        win_mc = mc_from_title(p.game_window.title if p.game_window else None)
        for c in candidates(p, heads):
            log_mc = c.head.launch.get("mc")
            if win_mc and log_mc and win_mc != log_mc:
                continue
            pairs.append((abs(c.delta), p.pid, c))
    pairs.sort(key=lambda x: (x[0], x[1]))
    result: dict[int, list[Candidate]] = {p.pid: [] for p in procs}
    taken: set[str] = set()
    chosen: set[int] = set()
    for _, pid, c in pairs:                  # gagnant : le couple le plus proche en temps
        if pid in chosen or c.head.path in taken:
            continue
        result[pid].append(c)
        chosen.add(pid)
        taken.add(c.head.path)
    if exclusive_only:
        return result
    for _, pid, c in pairs:                  # puis les autres possibilités, pour l'affichage
        if c not in result[pid]:
            result[pid].append(c)
    return result
