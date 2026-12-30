"""État affiché (info-bulle, fenêtre) : instantané calculé à la fin de chaque cycle du tracker."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import brand, stats
from .cli import fmt
from .i18n import language, t
from .store import Store

if TYPE_CHECKING:
    from .tracker import Tracker

log = logging.getLogger("mctracker.status")

IDLE, PLAYING, AFK, ERROR, PAUSED = "idle", "playing", "afk", "error", "paused"
TOOLTIP_MAX = 127          # szTip de NOTIFYICONDATAW : 128 caractères, zéro final compris


@dataclass(frozen=True)
class Game:
    instance: str
    state: str
    where: str | None
    afk: bool

    def label(self) -> str:
        # nom enregistré en base quand le dossier est introuvable (detect/) : traduit à l'affichage
        name = t("common.unknown_instance") if self.instance == "Instance inconnue" else self.instance
        parts = [name + (" :" if language() == "fr" else ":"), self.state]
        if self.where:
            parts.append(self.where)
        if self.afk:
            parts.append(t("game.afk"))
        return " ".join(parts)


@dataclass(frozen=True)
class Snapshot:
    state: str
    games: tuple[Game, ...] = ()
    today: float | None = None       # temps de jeu du jour (s)
    error: str | None = None

    def status_line(self) -> str:
        if self.error:
            return t("state.error", error=self.error)
        if self.state == PAUSED:
            return t("state.paused")
        if not self.games:
            return t("state.idle")
        return t("state.playing", games=", ".join(g.label() for g in self.games))

    def today_line(self) -> str | None:
        return None if self.today is None else t("today.line", time=fmt(self.today))

    def tooltip(self) -> str:
        lines = [f"{brand.APP_NAME} — {self.status_line()}"]
        if (t := self.today_line()):
            lines.append(t)
        text = "\n".join(lines)
        if len(text) > TOOLTIP_MAX:
            first = lines[0][: TOOLTIP_MAX - 1 - (len(lines[1]) + 1 if len(lines) > 1 else 0)] + "…"
            text = "\n".join([first, *lines[1:]])[:TOOLTIP_MAX]
        return text


STARTING = Snapshot(IDLE, error=None)


def snapshot(tracker: "Tracker", store: Store, now: float, *, include_afk: bool) -> Snapshot:
    """État courant (à appeler dans le thread du tracker : il lit la base)."""
    games = []
    active = set(tracker.active.values())
    for sess in store.open_sessions():
        if sess.id not in active:
            continue
        seg = store.open_segment(sess.id)
        state, where, afk = ("MENU", None, False) if seg is None else \
            (seg.state, seg.server or seg.world, bool(seg.afk))
        games.append(Game(sess.instance or "?", state, where, afk))
    try:
        midnight = stats.local_midnight(stats.day_of(now))
        today: float | None = stats.totals(stats.load(store, midnight, now)).play(include_afk)
    except Exception:
        log.exception("Calcul du temps du jour impossible")
        today = None
    error = tracker.error or next(iter(tracker.watch_errors.values()), None)
    if error:
        state = ERROR
    elif not games:
        state = IDLE
    else:
        state = AFK if all(g.afk for g in games) else PLAYING
    return Snapshot(state, tuple(games), today, error)
