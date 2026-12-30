"""ProcessScanner : les clients Minecraft en cours, sans jamais lire la ligne de commande.

Un java n'est reconnu qu'avec des preuves qui arrivent après son lancement : le log
(`latest.log`, quelques secondes) et la fenêtre GLFW (≈ 10 s). On attend donc les deux, au plus
`GRACE` secondes après la création du processus ; passé ce délai, on décide avec ce qu'on a
(fenêtre ou log = client). Un java sans aucune preuve n'est JAMAIS écarté pour de bon : il est
revérifié toutes les `RECHECK` secondes jusqu'à sa fin (fenêtre ou log tardifs). Une décision
« client » est mise en cache par (pid, heure de création). La session démarre à la création du
processus : attendre ne fait perdre aucun temps.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..discovery import InstanceResolver, discover, norm
from ..logparser import LogParser
from .facts import Key, ProcFacts, scan_java
from .identify import Identity, identify
from .logmatch import assign, scan_logs

log = logging.getLogger("mctracker.detect")

GRACE = 120.0
RECHECK = 30.0       # s entre deux vérifications d'un java sans preuve, après GRACE


@dataclass(frozen=True)
class GameProcess:
    pid: int
    create_time: float
    exe: str
    instance_key: str
    game_dir: str | None         # None : instance inconnue (pas de log retrouvé)
    instance_name: str
    launcher: str
    mc_version: str | None
    loader: str
    loader_version: str | None

    def label(self) -> str:
        loader = self.loader + (f" {self.loader_version}" if self.loader_version else "")
        return f"{self.instance_name} [{self.launcher}] MC {self.mc_version or '?'} / {loader}"


def _game_process(p: ProcFacts, ident: Identity) -> GameProcess:
    return GameProcess(
        pid=p.pid, create_time=p.create_time, exe=p.name,
        instance_key=norm(ident.game_dir) if ident.game_dir else f"unknown:{p.pid}",
        game_dir=ident.game_dir, instance_name=ident.instance or "Instance inconnue",
        launcher=ident.launcher or "unknown", mc_version=ident.mc_version,
        loader=ident.loader or "unknown", loader_version=ident.loader_version)


class ProcessScanner:
    def __init__(self, cfg: dict[str, Any], resolver: InstanceResolver, *,
                 scan: Callable[..., Any] = scan_java, now: Callable[[], float] = time.time):
        self.cfg = cfg
        self.java_names = [n.lower() for n in
                           cfg.get("detection", {}).get("java_process_names", ["java.exe", "javaw.exe"])]
        self.resolver = resolver
        self.parser = LogParser(cfg.get("logs", {}).get("events", {}))
        self._scan = scan
        self._now = now
        self._done: dict[Key, GameProcess] = {}           # clients décidés
        self._later: dict[Key, float] = {}                # sans preuve : prochaine vérification
        self._taken: dict[Key, str] = {}                  # log attribué à un processus décidé
        self._refresh = False
        self.identifying = 0          # java avec une preuve (fenêtre ou log) mais pas encore décidés

    def refresh(self) -> None:
        """Dossiers d'instances changés (ajout manuel) : au prochain scan, resolver reconstruit et
        jeux « instance inconnue » re-décidés. Appelable depuis un autre thread."""
        self._refresh = True

    def _do_refresh(self) -> None:
        self._refresh = False
        self.resolver = InstanceResolver(self.cfg, self.resolver.official_dir)
        for key in [k for k, gp in self._done.items() if gp.game_dir is None]:
            del self._done[key]
        self._later.clear()

    def scan(self, *, final: bool = False) -> list[GameProcess]:
        """`final` : décider tout de suite, sans attendre les preuves (commande ponctuelle)."""
        if self._refresh:
            self._do_refresh()
        now = self._now()
        skip = set(self._done)
        if not final:
            skip |= {k for k, t in self._later.items() if t > now}
        facts, alive = self._scan(self.java_names, skip=skip)
        for table in (self._done, self._later, self._taken):
            for key in [k for k in table if k not in alive]:
                del table[key]
        self.identifying = 0
        if facts:
            self._decide(facts, final, now)
        return list(self._done.values())

    def _decide(self, facts: list[ProcFacts], final: bool, now: float) -> None:
        taken = set(self._taken.values())
        instances = discover(self.cfg, self.resolver)
        heads = [h for h in scan_logs(instances, self.parser, min(p.create_time for p in facts))
                 if h.path not in taken]
        matched = assign(facts, heads, exclusive_only=True)
        for p in facts:
            key = (p.pid, p.create_time)
            cands = matched[p.pid]
            if not final and not (p.game_window and cands) and now - p.create_time < GRACE:
                if p.game_window or cands:
                    self.identifying += 1
                continue                                  # preuves pas encore toutes là
            ident = identify(p, cands, self.resolver)
            if not ident.is_client:
                self._later[key] = now + RECHECK
                continue
            self._later.pop(key, None)
            gp = self._done[key] = _game_process(p, ident)
            if cands:
                self._taken[key] = cands[0].head.path
            log.info("Minecraft détecté : pid=%s %s (%s) preuves=%s", gp.pid, gp.label(),
                     gp.game_dir or "dossier inconnu", ",".join(ident.evidence))
