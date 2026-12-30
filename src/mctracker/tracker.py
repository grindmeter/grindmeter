"""Boucle de suivi : processus Minecraft -> sessions SQLite, avec heartbeat.

Le découpage en segments (MENU/SOLO/MULTI/QUEUE + drapeau AFK) est délégué à un
`InstanceWatch` par processus (voir watch.py) ; sans `observer`, chaque session n'a qu'un
segment MENU (temps de processus seul).

Règles :
- nouveau processus -> session ouverte ; début = heure de création du processus, sauf si une
  session de ce même processus a déjà été enregistrée (tracker arrêté puis relancé) : début =
  maintenant. Le temps où le tracker ne tournait pas n'est jamais compté pour un jeu déjà suivi ;
- processus disparu -> session fermée maintenant (ou au dernier heartbeat après un trou) ;
- écart entre deux cycles > `gap_factor` × intervalle (veille, gel) -> le segment ouvert est
  fermé au dernier heartbeat et un nouveau commence ; la session continue ;
- arrêt propre du tracker -> les sessions ouvertes sont fermées ;
- horloge qui recule (réglage manuel, resynchronisation) : l'heure est bloquée au dernier instant
  déjà enregistré jusqu'à ce que l'horloge le rattrape (`_now`) ; jamais de heartbeat qui recule ni de
  segments qui se chevauchent (le temps « rejoué » n'est pas compté deux fois) ;
- `importer` (import auto des anciens logs) : au démarrage, après la prise en charge des jeux
  en cours (pour ne pas importer ce qui est suivi en live), puis IMPORT_DELAY s après chaque
  lancement du jeu (c'est là que log4j archive le latest.log précédent).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Callable, Iterable

from .detect import GameProcess
from .store import Store

if TYPE_CHECKING:
    from .watch import InstanceWatch, Observer

log = logging.getLogger("mctracker.tracker")

ProcKey = tuple[int, float]
IMPORT_DELAY = 90.0


class Tracker:
    def __init__(self, store: Store, scan: Callable[[], Iterable[GameProcess]], *,
                 interval: float = 5.0, gap_factor: float = 3.0,
                 clock: Callable[[], float] = time.time, observer: "Observer | None" = None,
                 on_tick: "Callable[[Tracker], None] | None" = None,
                 importer: "Callable[[], object] | None" = None):
        self.store = store
        self.scan = scan
        self.interval = float(interval)
        self.gap = gap_factor * self.interval
        self.clock = clock
        self.active: dict[ProcKey, int] = {}   # processus -> id de session ouverte
        self.observer = observer
        self.watches: dict[ProcKey, "InstanceWatch"] = {}
        self.game_dirs: dict[ProcKey, str | None] = {}   # dossier connu à l'ouverture de la session
        self.last_tick: float | None = None
        self.on_tick = on_tick                 # appelé après chaque cycle (tray), dans ce thread
        self.error: str | None = None          # dernier cycle raté (None = tout va bien)
        self.watch_errors: dict[ProcKey, str] = {}   # instance en erreur -> message
        self._stop = threading.Event()
        self.importer = importer
        self._import_at: float | None = None
        self._floor: float | None = None       # plus grand instant déjà enregistré (horloge qui recule)
        self._clock_back = False

    def _now(self) -> float:
        """Heure du cycle, jamais avant un instant déjà enregistré (voir l'en-tête)."""
        now = self.clock()
        if self._floor is not None and now < self._floor:
            if not self._clock_back:
                log.warning("L'horloge a reculé de %.0f s : heure bloquée au %s jusqu'à ce qu'elle le rattrape",
                            self._floor - now, time.strftime("%H:%M:%S", time.localtime(self._floor)))
                self._clock_back = True
            return self._floor
        if self._clock_back:
            log.info("Horloge revenue après le dernier instant enregistré")
            self._clock_back = False
        self._floor = now
        return now

    # --- cycle de vie -------------------------------------------------------------

    def start(self) -> None:
        """Réparation au démarrage, puis prise en charge des jeux déjà lancés."""
        procs = list(self.scan())
        alive = {(gp.pid, gp.create_time) for gp in procs}
        now = self._now()
        latest = max((sess.heartbeat for sess in self.store.open_sessions()
                      if sess.source == "live" and sess.proc_key in alive), default=None)
        if latest is not None and latest > now:      # horloge reculée pendant que le tracker était arrêté
            self._floor = latest
            now = self._now()
        for sess in self.store.repair(alive, now, self.gap):
            self.active[sess.proc_key] = sess.id  # type: ignore[index]
            self.game_dirs[sess.proc_key] = sess.game_dir  # type: ignore[index]
        self.last_tick = now
        if self.observer:
            self.observer.begin_tick(now)
        self._sync(procs, now, gap=False)
        self._run_import()

    def _run_import(self) -> None:
        self._import_at = None
        if self.importer is None:
            return
        try:
            self.importer()
        except Exception:   # l'import ne doit jamais empêcher le suivi
            log.exception("Erreur pendant l'import automatique")

    def tick(self) -> None:
        if self.last_tick is None:
            self.start()
            return
        now = self._now()
        last = self.last_tick
        gap = now - last > self.gap
        if gap:
            log.warning("Trou de %.0f s dans le suivi (veille ?) : segments coupés", now - last)
            for sid in self.active.values():
                self.store.split_segment(sid, last, now)
        if self.observer:
            self.observer.begin_tick(now)
        self._sync(list(self.scan()), now, gap=gap, last=last)
        self.last_tick = now
        if self._import_at is not None and now >= self._import_at:
            self._run_import()

    def shutdown(self) -> None:
        """Arrêt propre : ferme les sessions ouvertes."""
        now = self._now()
        last = self.last_tick
        end = last if last is not None and now - last > self.gap else now
        for sid in self.active.values():
            self.store.close_session(sid, end)
            log.info("Session %s fermée (arrêt du tracker)", sid)
        self.active.clear()
        self.watches.clear()

    def run(self) -> None:
        """Boucle bloquante jusqu'à `stop()` (ou Ctrl+C)."""
        try:
            while True:
                self.safe_tick()
                if self._stop.wait(self._sleep_time()):
                    break
        finally:
            self.shutdown()

    def safe_tick(self) -> None:
        """Un cycle (le premier fait le démarrage) ; une erreur est notée, pas propagée."""
        try:
            self.tick()
            self.error = None
        except Exception as exc:  # un cycle raté ne doit pas tuer le service
            log.exception("Erreur pendant un cycle")
            self.error = f"{type(exc).__name__}: {exc}"
        if self.on_tick:
            try:
                self.on_tick(self)
            except Exception:
                log.exception("Erreur dans on_tick")

    def stop(self) -> None:
        self._stop.set()

    def _sleep_time(self) -> float:
        if self.last_tick is None:   # démarrage pas encore réussi : on réessaie au cycle suivant
            return self.interval if self.error else 0.0
        return min(self.interval, max(0.0, self.interval - (self.clock() - self.last_tick)))

    # --- synchronisation processus <-> sessions -----------------------------------

    def _sync(self, procs: list[GameProcess], now: float, *, gap: bool,
              last: float | None = None) -> None:
        current = {(gp.pid, gp.create_time): gp for gp in procs}
        for key in list(self.active):
            if key not in current:
                sid = self.active[key]
                end = last if (gap and last is not None) else now
                self.store.close_session(sid, end)      # erreur (base verrouillée…) : réessayé au cycle suivant
                del self.active[key]
                log.info("Session %s fermée (processus %s terminé)", sid, key[0])
                self.watch_errors.pop(key, None)
                self.game_dirs.pop(key, None)
                watch = self.watches.pop(key, None)
                if watch:
                    watch.forget()
        for key, gp in current.items():
            if key not in self.active:
                self.active[key] = self._open(gp, now)
                if self.importer is not None:
                    self._import_at = now + IMPORT_DELAY
        for key, sid in self.active.items():
            self._reidentify(key, sid, current.get(key))
        if self.observer:
            for key, sid in self.active.items():
                self._watch(key, sid, current[key], now)
        self.store.heartbeat(self.active.values(), now)

    def _reidentify(self, key: ProcKey, sid: int, gp: GameProcess | None) -> None:
        """Instance inconnue devenue connue (dossier ajouté en cours de partie) : la session est
        mise à jour sans rien perdre, et le suivi du log démarre (historique rejoué)."""
        if gp is None or gp.game_dir is None or self.game_dirs.get(key) is not None:
            return
        self.game_dirs[key] = gp.game_dir
        self.store.update_session_identity(
            sid, instance=gp.instance_name, game_dir=gp.game_dir, launcher=gp.launcher,
            mc_version=gp.mc_version, loader=gp.loader, loader_version=gp.loader_version)
        watch = self.watches.pop(key, None)
        if watch:
            watch.forget()
        seg = self.store.open_segment(sid)
        if seg is not None and seg.state == "MULTI":
            # multi déduit du réseau par le suivi sans log : le nouveau suivi (log, ou même repli)
            # le re-détectera ; on ne garde pas un état que plus rien ne ferait finir
            self.store.update_open_segment(sid, "MENU", None, None, seg.afk)
        log.info("Session %s : instance identifiée (%s)", sid, gp.label())

    def _watch(self, key: ProcKey, sid: int, gp: GameProcess, now: float) -> None:
        assert self.observer is not None
        try:
            watch = self.watches.get(key)
            if watch is None:
                watch = self.watches[key] = self.observer.watch(
                    session_id=sid, pid=gp.pid, create_time=gp.create_time, game_dir=gp.game_dir, now=now,
                    launcher=gp.launcher)
            watch.tick(self.store, now)
            self.watch_errors.pop(key, None)
        except Exception as exc:  # une instance en erreur ne doit pas bloquer les autres
            log.exception("Erreur de suivi de la session %s", sid)
            self.watch_errors[key] = f"{type(exc).__name__}: {exc}"

    def _open(self, gp: GameProcess, now: float) -> int:
        start = min(gp.create_time, now) if gp.create_time else now
        if self.store.last_end_for_process(gp.pid, gp.create_time) is not None:
            # déjà suivi puis tracker arrêté : le temps non observé n'est pas compté
            start = now
        # jeu lancé avant le tracker : l'AFK de la période non observée est inconnu
        afk = None if now - start > self.gap else 0
        sid = self.store.open_session(
            pid=gp.pid, proc_ctime=gp.create_time, start=start, instance=gp.instance_name,
            game_dir=gp.game_dir, launcher=gp.launcher, mc_version=gp.mc_version,
            loader=gp.loader, loader_version=gp.loader_version, afk=afk)
        self.game_dirs[(gp.pid, gp.create_time)] = gp.game_dir
        log.info("Session %s ouverte : pid=%s %s", sid, gp.pid, gp.label())
        return sid
