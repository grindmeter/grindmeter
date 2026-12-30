"""Cœur de l'appli, sans interface : suivi, pause, état, événements, réglages.

L'interface (tray aujourd'hui, fenêtre pywebview ensuite) pilote `AppCore` et s'abonne à ses
callbacks ; elle ne touche ni au tracker ni à la base.

- Un thread de travail, seul à toucher la base SQLite. Il alterne entre deux modes :
  * **suivi** (`tracking_enabled`) : `Tracker` complet ;
  * **pause** (« Off reste Off », mémorisé dans settings.json) : on ne fait que détecter les
    jeux (`ProcessScanner`), sans rien enregistrer. Un jeu détecté déclenche UN événement
    `game_detected_paused` (par processus). `resume()` démarre le suivi : la session commence à
    la création du processus (le jeu lancé avant le clic est compté, le temps en pause jamais
    pour un jeu déjà suivi, voir tracker.py).
- `pause()` ferme les sessions ouvertes (le temps en pause n'est pas compté).
- Les réglages sont relus quand `settings.json` change (≤ CONFIG_CHECK s).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from . import config, migration, paths
from . import settings as settings_mod
from .i18n import set_language, t
from .status import ERROR, IDLE, PAUSED, STARTING, Snapshot, snapshot
from .store import Store

if TYPE_CHECKING:
    from .tracker import Tracker

log = logging.getLogger("mctracker.core")

CONFIG_CHECK = 30.0        # s entre deux vérifications de settings.json
V01_CHECK = 30.0           # s entre deux vérifications « la v0.1 tourne-t-elle ? » pendant le suivi

GAME_DETECTED_PAUSED = "game_detected_paused"
GAME_UNKNOWN_INSTANCE = "game_unknown_instance"
FATAL = "fatal"
V01_RUNNING = "v01_running"       # la v0.1 tourne : Grindmeter ne suit pas (double comptage)

# Sollicitations affichées par l'interface tant que le jeu tourne (clé = kind, pid)
PROMPT_PAUSED = "paused"            # suivi en pause, jeu détecté : « Reprendre »
PROMPT_UNKNOWN = "unknown"          # jeu sans dossier d'instance : « Ajouter son dossier »


@dataclass(frozen=True)
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


class AppCore:
    def __init__(self, settings: settings_mod.Settings | None = None, *,
                 cfg: dict[str, Any] | None = None,
                 on_snapshot: Callable[[Snapshot], None] | None = None,
                 on_event: Callable[[Event], None] | None = None,
                 on_settings: Callable[[], None] | None = None,
                 scanner_factory: Callable[[dict[str, Any]], Any] | None = None,
                 store_factory: Callable[[], Store] | None = None,
                 legacy_check: Callable[[], bool] | None = None):
        self.settings = settings or settings_mod.Settings()
        self._cfg_override = cfg
        self.cfg: dict[str, Any] = cfg if cfg is not None else config.load(settings=self.settings)
        set_language(self.settings.get("language"))
        self.snap: Snapshot = STARTING
        self.tracker: "Tracker | None" = None
        self._on_snapshot, self._on_event, self._on_settings = on_snapshot, on_event, on_settings
        self._scanner_factory = scanner_factory or self._default_scanner
        self._legacy_check = legacy_check or migration.legacy_running
        self._v01_checked = time.monotonic()
        self._store_factory = store_factory or (lambda: Store(paths.db_file()))
        self._lock = threading.RLock()
        self._tracking = bool(self.settings.get("tracking_enabled"))
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._worker: threading.Thread | None = None
        self._settings_mtime = self.settings.mtime()
        self._settings_checked = time.monotonic()
        self._announced: set[tuple[int, float]] = set()   # jeux déjà signalés pendant la pause
        self._unknown: set[tuple[int, float]] = set()     # jeux « instance inconnue » signalés
        self._prompts: dict[tuple[str, int], dict[str, Any]] = {}
        self._scanner: Any = None
        self.identifying = 0                              # jeux repérés, identification en cours

    # --- état ----------------------------------------------------------------------------

    @property
    def tracking(self) -> bool:
        return self._tracking

    def prompts(self) -> list[dict[str, Any]]:
        """Sollicitations en cours (jeu détecté pendant la pause, instance inconnue)."""
        with self._lock:
            return [dict(p) for p in self._prompts.values()]

    def dismiss_prompt(self, kind: str, pid: int) -> None:
        with self._lock:
            self._prompts.pop((kind, pid), None)

    def suggest_folders(self, pid: int | None = None) -> list[str]:
        """Dossiers dont `logs/latest.log` a été écrit depuis le lancement du jeu (celui de `pid`,
        sinon le plus ancien jeu « instance inconnue » en cours) : « c'est le bon dossier ? »."""
        from .api_roots import SUGGEST_ROOTS
        from .discovery import recent_log_dirs

        with self._lock:
            starts = [p["create_time"] for p in self._prompts.values()
                      if p["kind"] == PROMPT_UNKNOWN and (pid is None or p["pid"] == pid)]
        if not starts:
            return []
        return recent_log_dirs(SUGGEST_ROOTS, min(starts) - 60)

    def add_instance(self, path: str, name: str | None = None) -> str:
        """Ajoute un dossier d'instance (celui qui contient logs/ et saves/), le mémorise dans
        settings.json et le prend en compte tout de suite, jeu en cours compris. ValueError si
        le dossier n'existe pas ou n'a pas l'air d'une instance. Renvoie le chemin retenu."""
        from .discovery import _looks_like_instance, expand, norm
        from pathlib import Path

        p = Path(expand(path.strip().strip('"')))
        if not p.is_dir():
            raise ValueError("not_a_folder")
        if not _looks_like_instance(p):
            raise ValueError("not_an_instance")
        with self._lock:
            entries = self.settings.get("instances")
            if not any(norm(expand(e["path"])) == norm(p) for e in entries):
                entry = {"path": str(p)}
                if name and name.strip():
                    entry["name"] = name.strip()
                entries.append(entry)
                self.settings.update(instances=entries)
                self._settings_mtime = self.settings.mtime()
            self.cfg["instances"] = entries
            for key in [k for k in self._prompts if k[0] == PROMPT_UNKNOWN]:
                del self._prompts[key]
            self._unknown.clear()
        if self._scanner is not None and hasattr(self._scanner, "refresh"):
            self._scanner.refresh()
        log.info("Dossier d'instance ajouté : %s", p)
        self._wake.set()
        return str(p)

    # --- cycle de vie --------------------------------------------------------------------

    def start(self) -> None:
        self._worker = threading.Thread(target=self._loop, name="tracker")
        self._worker.start()

    def stop(self, timeout: float = 15.0) -> None:
        """Arrête tout et attend que le tracker ait fermé les sessions."""
        self._stopping.set()
        self._wake.set()
        with self._lock:
            if self.tracker is not None:
                self.tracker.stop()
        if self._worker is not None and self._worker is not threading.current_thread():
            self._worker.join(timeout)

    def pause(self) -> None:
        self.set_tracking(False)

    def resume(self) -> None:
        self.set_tracking(True)

    def set_tracking(self, enabled: bool) -> None:
        """Bascule suivi / pause et le mémorise (Off reste Off au prochain lancement)."""
        with self._lock:
            if enabled == self._tracking:
                return
            self._prompts = {k: v for k, v in self._prompts.items() if k[0] != PROMPT_PAUSED}
            self.settings.update(tracking_enabled=enabled)
            self._settings_mtime = self.settings.mtime()
            self._tracking = enabled
            if not enabled and self.tracker is not None:
                # les jeux déjà suivis, mis en pause volontairement, ne sont pas « détectés »
                self._announced |= set(self.tracker.active)
                self.tracker.stop()          # ferme les sessions ouvertes
        log.info("Suivi %s", "repris" if enabled else "mis en pause")
        if enabled:
            self._publish(STARTING)
        self._wake.set()

    # --- thread de travail ---------------------------------------------------------------

    @staticmethod
    def _default_scanner(cfg: dict[str, Any]) -> Any:
        from .detect import ProcessScanner
        from .discovery import InstanceResolver
        return ProcessScanner(cfg, InstanceResolver(cfg))

    def _loop(self) -> None:
        try:
            store = self._store_factory()
            scanner = self._scanner = self._scanner_factory(self.cfg)
        except Exception as exc:
            log.exception("Démarrage du suivi impossible")
            self._fatal(exc)
            return
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                if self._tracking and self._v01_blocks():
                    self._run_blocked()
                elif self._tracking:
                    self._run_tracker(store, scanner)
                else:
                    self._run_paused(scanner)
        except Exception as exc:
            log.exception("Le suivi s'est arrêté sur une erreur")
            self._fatal(exc)
        finally:
            store.close()
            log.info("Tracker arrêté")

    def _v01_blocks(self) -> bool:
        try:
            return bool(self._legacy_check())
        except Exception:
            log.exception("Vérification « v0.1 en cours » impossible")
            return False

    def _run_blocked(self) -> None:
        """La v0.1 tourne : rien n'est suivi ni enregistré (sinon tout serait compté deux fois).
        Le réglage « suivi activé » n'est pas modifié ; on reprend tout seul quand la v0.1 s'arrête."""
        interval = float(self.cfg["tracker"]["poll_interval"])
        self._publish(Snapshot(ERROR, error=t("v01.running")))
        self._emit(Event(V01_RUNNING))
        log.warning("La v0.1 tourne : suivi suspendu pour éviter le double comptage")
        while not self._stopping.is_set() and self._tracking:
            if self._wake.wait(interval):
                break
            if not self._v01_blocks():
                log.info("La v0.1 s'est arrêtée : le suivi reprend")
                break

    def _run_tracker(self, store: Store, scanner: Any) -> None:
        from .cli_tracker import auto_importer
        from .tracker import Tracker
        from .watch import Observer

        cfg = self.cfg
        interval = float(cfg["tracker"]["poll_interval"])
        with self._lock:
            if self._stopping.is_set() or not self._tracking:
                return
            self.tracker = Tracker(store, lambda: self._scan_tracked(scanner), interval=interval,
                                   gap_factor=cfg["tracker"].get("gap_factor", 3),
                                   observer=Observer(cfg), on_tick=self._on_tick,
                                   importer=auto_importer(cfg, store))
        log.info("Suivi démarré (intervalle %ss, base %s)", interval, paths.db_file())
        try:
            self.tracker.run()
        finally:
            with self._lock:
                self.tracker = None

    def _scan_tracked(self, scanner: Any) -> list[Any]:
        procs = list(scanner.scan())
        self.identifying = int(getattr(scanner, "identifying", 0) or 0)
        unknown = {(gp.pid, gp.create_time): gp for gp in procs if gp.game_dir is None}
        with self._lock:
            for key, gp in unknown.items():
                if key not in self._unknown:
                    self._unknown.add(key)
                    self._prompts[(PROMPT_UNKNOWN, gp.pid)] = {
                        "kind": PROMPT_UNKNOWN, "pid": gp.pid, "instance": gp.instance_name,
                        "create_time": gp.create_time}
                    self._emit(Event(GAME_UNKNOWN_INSTANCE, {"instance": gp.instance_name, "pid": gp.pid}))
            self._unknown &= set(unknown)
            for k in [k for k in self._prompts if k[0] == PROMPT_UNKNOWN
                      and not any(pid == k[1] for pid, _ in unknown)]:
                del self._prompts[k]
        return procs

    def _run_paused(self, scanner: Any) -> None:
        interval = float(self.cfg["tracker"]["poll_interval"])
        self._publish(Snapshot(PAUSED))
        log.info("Suivi en pause : détection seule, rien n'est enregistré")
        while not self._stopping.is_set() and not self._tracking:
            try:
                alive: set[tuple[int, float]] = set()
                procs = scanner.scan()
                self.identifying = int(getattr(scanner, "identifying", 0) or 0)
                for gp in procs:
                    key = (gp.pid, gp.create_time)
                    alive.add(key)
                    if key not in self._announced:
                        self._announced.add(key)
                        with self._lock:
                            self._prompts[(PROMPT_PAUSED, gp.pid)] = {
                                "kind": PROMPT_PAUSED, "pid": gp.pid, "instance": gp.instance_name}
                        self._emit(Event(GAME_DETECTED_PAUSED, {
                            "instance": gp.instance_name, "pid": gp.pid, "game_dir": gp.game_dir}))
                self._announced &= alive
                with self._lock:
                    for k in [k for k in self._prompts if k[0] == PROMPT_PAUSED
                              and not any(pid == k[1] for pid, _ in alive)]:
                        del self._prompts[k]
            except Exception:
                log.exception("Détection en pause impossible")
            self._maybe_reload()
            if self._wake.wait(interval):
                break

    # --- état publié ---------------------------------------------------------------------

    def _on_tick(self, tracker: "Tracker") -> None:
        snap = snapshot(tracker, tracker.store, tracker.clock(),
                        include_afk=bool(self.cfg.get("stats", {}).get("include_afk", False)))
        self._publish(snap)
        self._maybe_reload()
        if time.monotonic() - self._v01_checked >= V01_CHECK:
            self._v01_checked = time.monotonic()
            if self._v01_blocks():
                log.warning("La v0.1 vient de démarrer : suivi suspendu, sessions fermées")
                tracker.stop()

    def _publish(self, snap: Snapshot) -> None:
        old, self.snap = self.snap, snap
        if snap != old and self._on_snapshot:
            try:
                self._on_snapshot(snap)
            except Exception:
                log.exception("Erreur dans on_snapshot")

    def _emit(self, event: Event) -> None:
        if self._on_event:
            try:
                self._on_event(event)
            except Exception:
                log.exception("Erreur dans on_event")

    def _fatal(self, exc: Exception) -> None:
        self._publish(Snapshot(ERROR, error=f"suivi arrêté ({type(exc).__name__}: {exc})"))
        self._emit(Event(FATAL, {"error": f"{type(exc).__name__}: {exc}"}))

    # --- réglages ------------------------------------------------------------------------

    def _maybe_reload(self) -> None:
        if time.monotonic() - self._settings_checked < CONFIG_CHECK:
            return
        self._settings_checked = time.monotonic()
        self.reload_settings()

    def update_settings(self, **changes: Any) -> None:
        """Change des réglages (depuis la fenêtre) et les applique tout de suite : config,
        langue, démarrage auto (via `on_settings`). ValueError si une valeur est invalide."""
        with self._lock:
            self.settings.update(**changes)
            self.reload_settings(force=True)

    def refresh_instances(self) -> None:
        if self._scanner is not None and hasattr(self._scanner, "refresh"):
            self._scanner.refresh()
        self._wake.set()

    def reload_settings(self, force: bool = False) -> bool:
        """Relit settings.json s'il a changé (modifié à la main ou par une autre fenêtre)."""
        mtime = self.settings.mtime()
        if mtime == self._settings_mtime and not force:
            return False
        self._settings_mtime = mtime
        self.settings.load()
        if self._cfg_override is None:
            new = config.load(settings=self.settings)
            self.cfg.update(new)             # même dict : l'Observer / le scanner le voient
        set_language(self.settings.get("language"))
        want = bool(self.settings.get("tracking_enabled"))
        if want != self._tracking:
            with self._lock:
                self._tracking = want
                if not want and self.tracker is not None:
                    self._announced |= set(self.tracker.active)
                    self.tracker.stop()
            self._wake.set()
        if self._on_settings:
            try:
                self._on_settings()
            except Exception:
                log.exception("Erreur dans on_settings")
        return True
