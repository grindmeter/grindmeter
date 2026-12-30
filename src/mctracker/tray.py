"""Icône dans la zone de notification : le tracker tourne en arrière-plan, sans console.

Lancé par `pythonw -m mctracker tray` (démarrage de Windows : `--at-login`, voir autostart.py).

- L'icône existe tant que le tracker tourne, et dit ce qu'il fait (icônes du kit de marque,
  `tray_icons`) : symbole seul = actif, aucun jeu ; pastille verte = jeu suivi ; orange = AFK ;
  grise = pause ; rouge = erreur ou v0.1 qui tourne (détail dans l'info-bulle, le menu et le log).
- Menu : état, temps de jeu du jour, Ouvrir (la fenêtre pywebview : pas de serveur HTTP),
  suivi activé, case « Démarrer avec Windows », journal, Quitter (ferme proprement les sessions).
- Le tracker tourne dans un thread à lui (la base SQLite n'est touchée que là) ; l'état
  affiché est un instantané calculé après chaque cycle.
- Arrêt / déconnexion de Windows : WM_ENDSESSION ferme les sessions avant que le processus
  soit tué (sinon elles seraient réparées au dernier heartbeat au prochain démarrage).
"""
from __future__ import annotations

import logging
import sys
import threading
from typing import TYPE_CHECKING, Any

from . import autostart, brand, paths, tray_icons, wakeup, webview2
from .api import WindowApi
from .appcore import (FATAL, GAME_DETECTED_PAUSED, GAME_UNKNOWN_INSTANCE, V01_RUNNING, AppCore,
                      Event)
from . import settings as settings_mod
from .i18n import set_language, t
from .settings import Settings
from .status import (AFK, ERROR, IDLE, PAUSED, PLAYING, STARTING, TOOLTIP_MAX, Game, Snapshot,  # noqa: F401
                     snapshot)

if TYPE_CHECKING:
    from PIL.Image import Image

log = logging.getLogger("mctracker.tray")

APP_NAME = brand.APP_NAME
WM_NOTIFY = 0x0111                  # message de rappel de l'icône (pystray)
NIN_BALLOONUSERCLICK = 0x0405       # clic sur une notification
CTRL_EVENTS = (0, 1, 2, 5, 6)         # Ctrl+C, Ctrl+Break, fermeture de la console, déconnexion, arrêt
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016


# --- icônes ----------------------------------------------------------------------------

def make_icon(state: str) -> "Image":
    """Image de l'icône d'un état (le .ico du kit de marque, voir `tray_icons`)."""
    return tray_icons.image(state)


# --- application -------------------------------------------------------------------------

def message_box(text: str, *, error: bool = False) -> None:
    """Boîte de dialogue (pythonw n'a pas de console pour afficher quoi que ce soit)."""
    if sys.platform == "win32":
        import ctypes
        flags = 0x10 if error else 0x40          # MB_ICONERROR / MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags | 0x10000)  # MB_SETFOREGROUND
    else:
        print(text, file=sys.stderr)


class TrayApp:
    def __init__(self, cfg: dict[str, Any] | None = None, *, registry: autostart.Registry | None = None,
                 settings: Settings | None = None, at_login: bool = False):
        self.registry = registry
        self.at_login = at_login
        self.snap = STARTING
        self.icon: Any = None
        self.win: Any = None
        self._quit_event = threading.Event()
        self.core = AppCore(settings, cfg=cfg, on_snapshot=self._show, on_event=self._on_event,
                            on_settings=self._on_settings)
        self.api = WindowApi(self.core)

    @property
    def cfg(self) -> dict[str, Any]:
        return self.core.cfg

    # --- démarrage / arrêt -------------------------------------------------------------

    def run(self) -> int:
        import pystray

        from .window import AppWindow

        self._sync_autostart()
        tray_icons.ensure_dpi_aware()
        self.icon = tray_icons.Icon("mctracker", state=IDLE, title=f"{APP_NAME} — {t('state.starting')}",
                                    menu=self._menu(pystray))
        self._hook_end_session()
        self._hook_balloon_click()
        self._hook_console_ctrl()
        self.core.start()
        self.icon.run_detached(setup=self._setup)     # pystray dans son thread, pywebview dans le principal
        try:
            if webview2.installed():
                self.win = AppWindow(self.api, hidden=self.at_login)
                listener = wakeup.ShowListener(paths.lock_file(), self.win.show)
                listener.start()                      # deuxième lancement = cette fenêtre s'ouvre
                try:
                    self.win.run()                    # bloquant jusqu'à « Quitter »
                finally:
                    listener.stop()
            else:
                # sans WebView2 : le suivi et l'icône continuent, seule la fenêtre manque
                log.error("WebView2 absent : fenêtre indisponible (%s)", webview2.DOWNLOAD_URL)
                if not self.at_login:
                    message_box(t("webview2.missing", url=webview2.DOWNLOAD_URL), error=True)
                self._quit_event.wait()
        finally:
            self._shutdown()
        return 0

    def _setup(self, icon: Any) -> None:
        icon.visible = True

    def _notify(self, text: str, title: str) -> None:
        if self.icon is not None:
            try:
                self.icon.notify(text, title)
            except Exception:
                log.warning("Notification impossible", exc_info=True)

    def _on_event(self, event: Event) -> None:
        if event.kind == FATAL:
            self._notify(t("notify.fatal"), APP_NAME)
        elif event.kind == V01_RUNNING:
            self._notify(t("v01.running"), APP_NAME)
        elif event.kind == GAME_DETECTED_PAUSED:
            self._notify(t("notify.paused.body", instance=event.data.get("instance", "?")),
                         t("notify.paused.title"))
        elif event.kind == GAME_UNKNOWN_INSTANCE:
            self._notify(t("notify.unknown.body"), t("notify.unknown.title"))

    def _hook_console_ctrl(self) -> None:
        """Ctrl+C dans la console (`mctracker tray`) : même arrêt propre que « Quitter ». La boucle
        de la fenêtre bloque le thread principal, donc `signal` ne servirait à rien : Windows
        appelle ce rappel dans un thread à lui."""
        if sys.platform != "win32":
            return
        import ctypes

        @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
        def handler(ctrl_type: int) -> int:
            if ctrl_type not in CTRL_EVENTS:
                return 0
            log.info("Arrêt demandé depuis la console (événement %s)", ctrl_type)
            if self.icon is not None:
                self._quit(self.icon)
            return 1

        self._ctrl_handler = handler           # référence gardée : sinon le rappel est ramassé
        if not ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True):
            log.warning("Ctrl+C : rappel console non installé")

    def _hook_balloon_click(self) -> None:
        """Clic sur une notification : ouvre la fenêtre (l'accueil porte les boutons « Reprendre »
        et « Ajouter son dossier »). pystray n'a pas de rappel pour ça."""
        handlers = getattr(self.icon, "_message_handlers", None)
        if not isinstance(handlers, dict) or WM_NOTIFY not in handlers:
            return
        original = handlers[WM_NOTIFY]

        def on_notify(wparam: int, lparam: int) -> int:
            if lparam == NIN_BALLOONUSERCLICK:
                self._open_window()
                return 0
            return original(wparam, lparam)

        handlers[WM_NOTIFY] = on_notify

    def _stop_tracking(self, timeout: float = 15.0) -> None:
        """Arrête le tracker et attend qu'il ait fermé les sessions."""
        self.core.stop(timeout)

    def _shutdown(self) -> None:
        try:
            self._stop_tracking()
        except Exception:
            log.exception("Arrêt du suivi en échec")
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass

    def _hook_end_session(self) -> None:
        """Arrêt de Windows : la fenêtre cachée de pystray reçoit WM_QUERYENDSESSION /
        WM_ENDSESSION. Sans réponse, pystray renvoie 0 (« refuser l'arrêt »)."""
        handlers = getattr(self.icon, "_message_handlers", None)
        if not isinstance(handlers, dict):
            return

        def on_query(wparam: int, lparam: int) -> int:
            return 1

        def on_end(wparam: int, lparam: int) -> int:
            if wparam:                     # la session se termine vraiment
                log.info("Arrêt de Windows : fermeture des sessions")
                self._stop_tracking(timeout=4.0)
            return 0

        handlers[WM_QUERYENDSESSION] = on_query
        handlers[WM_ENDSESSION] = on_end

    # --- état affiché ------------------------------------------------------------------

    def _show(self, snap: Snapshot) -> None:
        old, self.snap = self.snap, snap
        icon = self.icon
        if icon is None or snap == old:
            return
        if snap.state != old.state:
            icon.set_state(snap.state)
            if snap.state == ERROR:
                log.warning("Icône en erreur : %s", snap.error)
        icon.title = snap.tooltip()
        try:
            icon.update_menu()
        except Exception:
            log.warning("Mise à jour du menu impossible", exc_info=True)

    # --- config / démarrage auto -----------------------------------------------------

    def _on_settings(self) -> None:
        """settings.json a changé (à la main, ou autre fenêtre) : registre et menu suivent."""
        self._sync_autostart()
        if self.icon is not None:
            self.icon.update_menu()

    def _reg(self) -> autostart.Registry:
        if self.registry is None:
            self.registry = autostart.default_registry()
        return self.registry

    def _sync_autostart(self) -> None:
        try:
            done = autostart.sync(autostart.configured(self.cfg), self._reg())
            if done != "inchangé":
                log.info("Démarrage auto %s", done)
        except Exception:
            log.exception("Démarrage auto : registre inaccessible")

    def _autostart_checked(self, item: Any = None) -> bool:
        try:
            return autostart.registered(self._reg()) is not None
        except Exception:
            return False

    def _toggle_autostart(self, icon: Any, item: Any) -> None:
        enabled = not self._autostart_checked()
        try:
            autostart.apply(enabled, self._reg(), settings=self.core.settings)
            self.cfg["tracker"]["autostart"] = enabled
            log.info("Démarrage auto %s (menu)", "activé" if enabled else "désactivé")
        except Exception as exc:
            log.exception("Impossible de changer le démarrage auto")
            icon.notify(t("tray.autostart_failed", error=exc), APP_NAME)
        icon.update_menu()

    # --- menu ------------------------------------------------------------------------

    def _menu(self, pystray: Any) -> Any:
        Item, Menu = pystray.MenuItem, pystray.Menu
        return Menu(
            Item(lambda _: self.snap.status_line()[:100], None, enabled=False),
            Item(lambda _: self.snap.today_line() or "", None, enabled=False,
                 visible=lambda _: self.snap.today_line() is not None),
            Menu.SEPARATOR,
            Item(lambda _: t("tray.open"), self._open_window, default=True),
            Item(lambda _: t("tray.tracking"), self._toggle_tracking, checked=lambda _: self.core.tracking),
            Item(lambda _: t("tray.autostart"), self._toggle_autostart, checked=self._autostart_checked),
            Item(lambda _: t("tray.log"), self._open_log),
            Menu.SEPARATOR,
            Item(lambda _: t("tray.quit"), self._quit),
        )

    def _open_window(self, icon: Any = None, item: Any = None) -> None:
        if self.win is not None:
            self.win.show("home")

    def _toggle_tracking(self, icon: Any, item: Any = None) -> None:
        self.core.set_tracking(not self.core.tracking)
        icon.update_menu()

    def _open_log(self, icon: Any = None, item: Any = None) -> None:
        self.api.open_log()

    def _quit(self, icon: Any, item: Any = None) -> None:
        """Chaque étape est tentée même si la précédente échoue, et toute erreur est journalisée : une
        exception ici (appelé depuis le thread de pystray, qui l'avale) laissait la fenêtre ouverte, donc
        le processus vivant avec le verrou, sans icône (18/11/2026 : `AppWindow.quit` manquante)."""
        log.info("Arrêt demandé depuis l'icône")
        steps = [("suivi", self._stop_tracking), ("icône", icon.stop), ("attente", self._quit_event.set)]
        if self.win is not None:
            steps.append(("fenêtre", self.win.quit))
        for name, step in steps:
            try:
                step()
            except Exception:
                log.exception("Arrêt : étape « %s » en échec", name)


def main(cfg: dict[str, Any], *, at_login: bool = False) -> int:
    """Point d'entrée de `mctracker tray`."""
    from .singleton import AlreadyRunning, SingleInstance

    # langue réglée AVANT toute boîte de dialogue (« tourne déjà », erreur fatale) : sinon le catalogue
    # de repli (anglais) s'affichait sur un Windows en français. Lecture sans effet de bord.
    set_language(settings_mod.peek("language"))

    try:
        import pystray  # noqa: F401
        import PIL  # noqa: F401
    except ImportError as exc:
        message_box(t("tray.no_icon", error=exc), error=True)
        return 1

    if at_login and not autostart.configured(cfg):
        # démarrage auto désactivé dans la config : on retire la valeur du registre et on s'en va
        try:
            autostart.sync(False, autostart.default_registry())
        except Exception:
            log.exception("Démarrage auto : registre inaccessible")
        log.info("Lancé au démarrage mais autostart = false : arrêt")
        return 0

    lock = SingleInstance(paths.lock_file())
    try:
        lock.acquire()
    except AlreadyRunning:
        log.info("Un tracker tourne déjà : ce lancement s'arrête")
        if not at_login and not wakeup.request_show(paths.lock_file()):
            message_box(t("tray.already_running"))
        return 2
    try:
        return TrayApp(at_login=at_login).run()
    except Exception as exc:
        log.exception("Erreur fatale du tray")
        message_box(t("tray.fatal", error=exc, log=paths.log_file()), error=True)
        return 1
    finally:
        lock.release()
