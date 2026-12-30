"""Machine à états d'une instance : événements du log + observations réseau -> changements d'état.

PURE (pas d'E/S) : le suivi live et l'import l'utilisent tous les deux.

États : MENU, SOLO, MULTI, QUEUE (l'AFK est un drapeau géré à part).

Multi : `Connecting to host, port` ne prouve pas qu'on est connecté (les mods de reconnexion
enchaînent les tentatives sans rien loguer quand elles échouent). La connexion reste donc
« en attente » jusqu'à une confirmation :
- réseau : la connexion TCP vers ce serveur est vue (`confirm`) ;
- log : un message de file d'attente / « Connected to the server. » ; avec `log_confirm`
  (import), aussi `join` (« Loaded N advancements », ligne de chat) ;
- mode `log_only` (import, ou résolution DNS impossible) : confirmée tout de suite.
Sans confirmation au bout de `timeout` secondes (`expire`), la tentative est abandonnée.
MULTI/QUEUE se termine sur déconnexion loguée, perte de la connexion TCP (`lost`), nouvelle
connexion, partie solo ou fermeture du jeu.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

MENU, SOLO, MULTI, QUEUE = "MENU", "SOLO", "MULTI", "QUEUE"
ONLINE = (MULTI, QUEUE)


@dataclass(frozen=True)
class Status:
    state: str = MENU
    server: str | None = None
    world: str | None = None


@dataclass(frozen=True)
class Change:
    at: float
    status: Status


@dataclass(frozen=True)
class Connect:
    host: str
    port: int
    at: float
    label: str        # nom affiché du serveur (celui d'origine en cas de transfert)


class StateMachine:
    def __init__(self, *, log_confirm: bool = False) -> None:
        # log_confirm : l'événement `join` confirme la tentative en attente (import, sans
        # preuve réseau). Pas en live : là, c'est la connexion TCP qui fait foi.
        self.log_confirm = log_confirm
        self.status = Status()
        self.pending: Connect | None = None    # connexion loguée, pas encore confirmée
        self.current: Connect | None = None    # connexion confirmée (MULTI/QUEUE)
        self._transfer_label: str | None = None

    # --- helpers ------------------------------------------------------------------

    def _set(self, at: float, status: Status, out: list[Change]) -> None:
        if status != self.status:
            self.status = status
            out.append(Change(at, status))
        if status.state not in ONLINE:
            self.current = None

    def _confirm(self, out: list[Change]) -> None:
        p = self.pending
        if p is None:
            return
        self.pending = None
        self.current = p
        if self.status.state in ONLINE and self.status.server == p.label:
            return  # transfert : on reste sur le même serveur
        self._set(p.at, Status(MULTI, p.label), out)

    # --- événements du log --------------------------------------------------------

    def feed(self, kind: str, data: dict[str, str], at: float, *, log_only: bool = False) -> list[Change]:
        out: list[Change] = []
        st = self.status
        if kind == "solo_start":
            self.pending = None
            self._transfer_label = None
            self._set(at, Status(SOLO), out)
        elif kind == "solo_world":
            world = data.get("world")
            if st.state == SOLO and world and world != st.world:
                self._set(at, replace(st, world=world), out)
        elif kind == "solo_stop":
            if st.state == SOLO:
                self._set(at, Status(), out)
        elif kind == "connect":
            host = data.get("host", "?")
            try:
                port = int(data.get("port", "25565"))
            except ValueError:
                port = 25565
            label = self._transfer_label or host
            transfer = self._transfer_label is not None
            self._transfer_label = None
            if st.state != MENU and not (transfer and st.state in ONLINE):
                self._set(at, Status(), out)
            self.pending = Connect(host, port, at, label)
            if log_only:
                self._confirm(out)
        elif kind == "transfer":
            if st.state in ONLINE or self.pending is not None:
                self._transfer_label = st.server if st.state in ONLINE else self.pending.label  # type: ignore[union-attr]
                self.pending = None
        elif kind == "disconnect":
            self.pending = None
            self._transfer_label = None
            if st.state in ONLINE:
                self._set(at, Status(), out)
        elif kind == "queue_start":
            if self.pending is not None:
                self._confirm(out)
            if self.status.state in ONLINE:
                self._set(at, replace(self.status, state=QUEUE), out)
        elif kind == "queue_end":
            if self.pending is not None:
                self._confirm(out)
            if self.status.state == QUEUE:
                self._set(at, replace(self.status, state=MULTI), out)
        elif kind == "join":
            if self.log_confirm and self.pending is not None:
                self._confirm(out)
        elif kind == "game_stop":
            self.pending = None
            self._transfer_label = None
            self._set(at, Status(), out)
        return out

    # --- observations réseau ------------------------------------------------------

    def confirm(self) -> list[Change]:
        """La connexion TCP de la tentative en attente a été vue."""
        out: list[Change] = []
        self._confirm(out)
        return out

    def lost(self, at: float) -> list[Change]:
        """La connexion TCP du serveur courant a disparu (départ volontaire, non logué)."""
        out: list[Change] = []
        if self.status.state in ONLINE and self.pending is None:
            self._set(at, Status(), out)
        return out

    def expire(self, now: float, timeout: float) -> list[Change]:
        """Abandonne une tentative jamais confirmée."""
        out: list[Change] = []
        p = self.pending
        if p is not None and now - p.at > timeout:
            self.pending = None
            if self.status.state in ONLINE:   # transfert raté
                self._set(p.at, Status(), out)
        return out
