"""Suivi live d'une instance : latest.log + réseau + AFK -> segments de la session.

À chaque cycle (`InstanceWatch.tick`) :
1. nouvelles lignes du log -> événements -> machine à états ;
2. tentative de connexion en attente : on cherche la connexion TCP du serveur (confirmation),
   ou on l'abandonne après `connect_timeout` ; en MULTI/QUEUE, la disparition de la connexion
   suivie termine le multi ;
3. AFK de l'instance ;
4. les changements sont appliqués dans l'ordre chronologique au segment ouvert de la session
   (nouveau segment, ou mise à jour sur place quand le changement ne peut pas être daté après
   le début du segment courant).

Lignes antérieures au démarrage du suivi (jeu lancé avant le tracker, ou tracker relancé) :
c'est de l'historique. Il est rejoué en mode « log seul » (pas de preuve réseau possible pour le passé),
seuls les changements postérieurs au début du segment ouvert sont enregistrés, avec AFK inconnu,
puis l'état obtenu est vérifié sur le réseau actuel.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .afk import AfkDetector, default_probe
from .logparser import LogParser, Timeline
from .net import Conn, NetProbe, Resolver, Target, match
from .netfallback import NameCache, ServerBook, candidates, display
from .state import MENU, MULTI, ONLINE, SOLO, Change, Status, StateMachine
from .store import Store
from .tailer import LogTail
from .worldlock import open_worlds

log = logging.getLogger("mctracker.watch")

HISTORY_SLACK = 10.0   # s : une ligne plus vieille que (début du suivi - ça) est de l'historique


def _hms(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


@dataclass
class _Pending:
    """Changement à appliquer : d'état (`status`) ou d'AFK (`afk`)."""
    at: float
    status: Status | None = None
    afk: int | None = None
    history: bool = False


class Observer:
    """Ressources partagées par toutes les instances suivies (config, sondes)."""

    def __init__(self, cfg: dict[str, Any], *, net_probe: Any = None, resolver: Resolver | None = None,
                 afk: AfkDetector | None = None):
        tr = cfg.get("tracker", {})
        self.parser = LogParser(cfg.get("logs", {}).get("events", {}))
        self.connect_timeout = float(tr.get("connect_timeout", 30))
        self.world_lock = bool(tr.get("world_lock", True))
        self.fallback_launchers = tuple(tr.get("net_fallback_launchers", ["lunar"]))
        self.world_probe: Any = None                    # test : remplace worldlock.is_locked
        self.claimed: dict[int, str] = {}               # pid -> monde solo annoncé par SON log
        self.ignored_ports = tuple(cfg.get("network", {}).get("ignored_ports", [80, 443]))
        self.net_probe = net_probe or NetProbe()
        self.resolver = resolver or Resolver()
        self.name_cache = NameCache()                   # repli réseau : IP:port -> nom (partagé)
        self._cfg, self._own_afk = cfg, afk is None
        self.afk = afk or AfkDetector(default_probe(),
                                      idle_minutes=tr.get("afk_threshold_minutes", 5),
                                      unfocused_minutes=tr.get("afk_unfocused_minutes", 5))

    def begin_tick(self, now: float) -> None:
        if self._own_afk:                              # seuil modifiable à chaud (Réglages)
            tr = self._cfg.get("tracker", {})
            self.afk.idle_limit = float(tr.get("afk_threshold_minutes", 5)) * 60.0
            self.afk.unfocused_limit = float(tr.get("afk_unfocused_minutes", 5)) * 60.0
        self.afk.sample(now)

    def saves_dirs(self, game_dir: str | None, launcher: str | None) -> list[Path]:
        """Dossiers `saves` à sonder pour le solo non logué : ceux de l'instance, et pour Lunar
        (dont le log ne dit rien du solo et dont les mondes sont dans .minecraft) celui du
        launcher officiel. Jamais d'autre dossier."""
        if not game_dir or not self.world_lock:
            return []
        from .discovery import expand
        out = [Path(game_dir) / "saves"]
        if launcher == "lunar":
            out.append(Path(expand("%APPDATA%/.minecraft")) / "saves")
        return out

    def server_book(self, game_dir: str | None, launcher: str | None) -> ServerBook:
        from .discovery import expand
        dats = [Path(game_dir) / "servers.dat"] if game_dir else []
        lunar: list[Path] = []
        if launcher == "lunar" or not game_dir:      # instance inconnue : on essaie les listes connues
            dats.append(Path(expand("%APPDATA%/.minecraft")) / "servers.dat")
            lunar.append(Path(expand("%USERPROFILE%/.lunarclient")) / "settings" / "game" / "metadata_fallback.json")
        return ServerBook(self.resolver, dats, lunar, self.name_cache)

    def watch(self, *, session_id: int, pid: int, create_time: float | None,
              game_dir: str | None, now: float, launcher: str | None = None) -> "InstanceWatch":
        return InstanceWatch(self, session_id=session_id, pid=pid, create_time=create_time,
                             game_dir=game_dir, now=now, launcher=launcher)


class InstanceWatch:
    def __init__(self, obs: Observer, *, session_id: int, pid: int, create_time: float | None,
                 game_dir: str | None, now: float, launcher: str | None = None):
        self.obs = obs
        self.sid = session_id
        self.pid = pid
        ref = create_time or now
        self.tail = LogTail(Path(game_dir) / "logs" / "latest.log", not_before=ref) if game_dir else None
        self.timeline = Timeline(ref)
        self.sm = StateMachine()
        self.history_until = now - HISTORY_SLACK
        self._history_pending = False
        self.conn: Conn | None = None        # connexion TCP suivie (serveur courant)
        self.target: Target | None = None
        self.net_ok = True                   # False : multi suivi par le log seul
        self.saves = obs.saves_dirs(game_dir, launcher)
        self.log_solo = False                # le log a déjà annoncé un monde solo dans cette session
        self.lock_world: str | None = None   # monde solo déduit de session.lock (le log n'en dit rien)
        self.fallback = game_dir is None or launcher in obs.fallback_launchers   # sans log : rien à contredire
        self.log_multi = False               # le log a déjà annoncé une connexion dans cette session
        self.fb_conn: Conn | None = None     # connexion serveur déduite du réseau (multi en cours)
        self.fb_seen: tuple[Conn, float] | None = None   # candidate vue une première fois
        self.book = obs.server_book(game_dir, launcher) if self.fallback else None

    # --- cycle ----------------------------------------------------------------------

    def tick(self, store: Store, now: float) -> None:
        changes: list[_Pending] = []
        history = False
        lines = self.tail.read_new() if self.tail else None
        if lines is not None:
            for ev in self.obs.parser.parse(lines):
                at = min(self.timeline.resolve(ev.tod), now)
                if at < self.history_until:
                    history = True
                elif history:
                    self._end_history()
                    history = False
                before = self.sm.pending
                out = self.sm.feed(ev.kind, ev.data, at, log_only=history)
                if ev.kind == "connect" and not history and self.sm.pending is not None \
                        and self.sm.pending is not before:
                    out += self._on_connect()
                changes += [_Pending(c.at, c.status, history=history) for c in out]
            if history:
                self._end_history()
        after_history = False
        if self._history_pending:
            self._history_pending = False
            after_history = True
        changes += [_Pending(c.at, c.status) for c in self._check_network(now, after_history=after_history)]
        if (net := self._probe_network(now)) is not None:
            changes.append(_Pending(net[0], net[1]))
        if (probe := self._probe_world(now)) is not None:
            changes.append(_Pending(now, probe))
        afk, since = self.obs.afk.state(self.pid, now)
        changes.append(_Pending(since, afk=afk))
        self._apply(store, changes, now)

    def _probe_network(self, now: float) -> tuple[float, Status] | None:
        """Multi non logué (Lunar) : une connexion TCP établie du jeu qui ressemble à un serveur
        de jeu (voir netfallback). Seulement tant que le log n'a jamais annoncé de connexion et
        que son état est « menu » ; confirmée à deux cycles de suite (pas de faux départ)."""
        if not self.fallback:
            return None
        if self.sm.pending is not None or self.sm.status.state in ONLINE:
            self.log_multi = True
        if self.log_multi:                         # le log (et sa preuve réseau) a la main
            self.fb_conn = self.fb_seen = None
            return None
        if self.sm.status.state != MENU:
            return None
        conns = self.obs.net_probe.connections(self.pid)
        if conns is None:
            return None
        cands = candidates(conns, self.obs.ignored_ports)
        if self.fb_conn is not None:
            if self.fb_conn in cands:
                return None
            log.info("Session %s : connexion %s fermée (repli réseau)", self.sid, display(self.fb_conn))
            self.fb_conn = self.fb_seen = None
            return now, Status(MENU)
        if not cands:
            self.fb_seen = None
            return None
        pick = cands[0]
        if self.fb_seen is None or self.fb_seen[0] != pick:
            self.fb_seen = (pick, now)
            return None
        name = None
        found = self.book.name_for(pick, self.obs.ignored_ports) if self.book else None
        if found:
            name = found[0]
        self.fb_conn = pick
        log.info("Session %s : serveur déduit du réseau : %s:%s%s", self.sid, pick.rip, pick.rport,
                 f" = {name} ({found[1]})" if found else " (absent des listes de serveurs : IP affichée)")
        return self.fb_seen[1], Status(MULTI, name or display(pick))

    def _probe_world(self, now: float) -> Status | None:
        """Solo non logué (Lunar) : un monde de `saves` est ouvert tant que son session.lock est
        verrouillé par le jeu (test de lecture d'1 octet, jamais de verrou de notre côté).
        Seulement si le log de cette session n'a jamais annoncé de solo, que son état est « menu »,
        et pour un monde que le log d'un AUTRE jeu ne revendique pas (saves partagés)."""
        st = self.sm.status
        if st.state == SOLO and st.world:
            self.log_solo = True
        self.obs.claimed.pop(self.pid, None)
        if st.state == SOLO and st.world:
            self.obs.claimed[self.pid] = st.world
        if not self.saves or self.log_solo or self.fb_conn is not None:
            return None
        if st.state != MENU:                       # le log (multi/file) a la main
            self.lock_world = None
            return None
        others = {w for pid, w in self.obs.claimed.items() if pid != self.pid}
        kw = {"probe": self.obs.world_probe} if self.obs.world_probe else {}
        worlds = [w for w in open_worlds(self.saves, **kw) if w not in others]
        world = (self.lock_world if self.lock_world in worlds else worlds[0]) if worlds else None
        if world == self.lock_world:
            return None
        self.lock_world = world
        log.info("Session %s : %s (session.lock)", self.sid, f"monde ouvert : {world}" if world else "plus de monde ouvert")
        return Status(SOLO, None, world) if world else Status(MENU)

    def _end_history(self) -> None:
        log.info("Session %s : historique du log rejoué, état %s", self.sid, self._label(self.sm.status))
        self._history_pending = True

    def forget(self) -> None:
        self.obs.afk.forget(self.pid)
        self.obs.claimed.pop(self.pid, None)

    # --- réseau ---------------------------------------------------------------------

    def _resolve(self, host: str, port: int) -> Target | None:
        try:
            return self.obs.resolver.resolve(host, port)
        except Exception:
            log.exception("Résolution de %s:%s impossible", host, port)
            return None

    def _on_connect(self) -> list[Change]:
        """Nouvelle tentative de connexion live : résolution, ou mode log seul si impossible."""
        p = self.sm.pending
        assert p is not None
        self.conn = None
        self.target = self._resolve(p.host, p.port)
        self.net_ok = bool(self.target and self.target.resolved)
        if not self.net_ok:
            log.warning("Session %s : %s:%s non résolu, multi suivi par le log seul", self.sid, p.host, p.port)
            return self.sm.confirm()
        return []

    def _check_network(self, now: float, *, after_history: bool) -> list[Change]:
        sm = self.sm
        if after_history and sm.status.state in ONLINE and sm.current is not None:
            # état reconstitué depuis le log : la connexion existe-t-elle encore ?
            cur = sm.current
            self.target = self._resolve(cur.host, cur.port)
            self.net_ok = bool(self.target and self.target.resolved)
        if sm.pending is None and sm.status.state not in ONLINE:
            self.conn = None
            return []
        if sm.pending is None and not self.net_ok:
            return []
        if self.target is None or not self.target.resolved:
            return []
        conns = self.obs.net_probe.connections(self.pid)
        if conns is None:
            return []
        found = match(self.target, conns, self.obs.ignored_ports)
        if sm.pending is not None:
            if found:
                self.conn = found[0]
                log.info("Session %s : connexion à %s confirmée (%s:%s, %s)", self.sid,
                         sm.pending.label, found[0].rip, found[0].rport, found[1])
                return sm.confirm()
            out = sm.expire(now, self.obs.connect_timeout)
            if sm.pending is None:
                seen = sorted({f"{c.rip}:{c.rport}" for c in conns if c.rport not in self.obs.ignored_ports})
                log.info("Session %s : tentative vers %s abandonnée (pas de connexion vers %s ; vues : %s)",
                         self.sid, self.target.host, self.target.describe(), ", ".join(seen) or "aucune")
            return out
        # MULTI/QUEUE confirmé
        if self.conn is None:
            if found:
                self.conn = found[0]
                log.info("Session %s : connexion %s suivie (%s:%s, %s)", self.sid, sm.status.server,
                         found[0].rip, found[0].rport, found[1])
                return []
            if after_history:
                log.info("Session %s : plus de connexion vers %s, retour au menu", self.sid, sm.status.server)
                return sm.lost(now)
            return []
        if self.conn not in conns:
            log.info("Session %s : connexion à %s fermée", self.sid, sm.status.server)
            self.conn = None
            return sm.lost(now)
        return []

    # --- application au store -------------------------------------------------------

    @staticmethod
    def _label(st: Status) -> str:
        return " ".join(x for x in (st.state, st.server or st.world) if x)

    def _apply(self, store: Store, changes: list[_Pending], now: float) -> None:
        seg = store.open_segment(self.sid)
        if seg is None:
            return
        cur = (seg.state, seg.server, seg.world, seg.afk)
        start = seg.start
        dirty = False   # état mis à jour par l'historique, pas encore écrit
        for ch in sorted(changes, key=lambda c: c.at):
            if ch.status is not None:
                st = ch.status
                if (st.state, st.server, st.world) == cur[:3]:
                    continue
                new = (st.state, st.server, st.world, cur[3])
            else:
                new = (*cur[:3], ch.afk)
                if new == cur:
                    continue
            if ch.history and ch.at <= seg.start:
                # antérieur au segment ouvert (déjà compté, ou jamais observé) : état seulement
                cur, dirty = new, True
                continue
            at = min(max(ch.at, start), now)
            only_world = new[0] == cur[0] and new[1] == cur[1] and new[3] == cur[3] and cur[2] is None
            if at <= start or only_world:
                store.update_open_segment(self.sid, *new)
            else:
                if dirty:
                    store.update_open_segment(self.sid, *cur)
                if ch.history:
                    new = (*new[:3], None)   # passé non observé : AFK inconnu
                store.new_segment(self.sid, at, state=new[0], server=new[1], world=new[2], afk=new[3])
                start = at
            dirty = False
            if new[:3] != cur[:3]:
                log.info("Session %s : %s depuis %s", self.sid, self._label(Status(*new[:3])), _hms(at))
            else:
                log.info("Session %s : %s depuis %s", self.sid, "AFK" if new[3] else "plus AFK", _hms(at))
            cur = new
        if dirty:
            store.update_open_segment(self.sid, *cur)
