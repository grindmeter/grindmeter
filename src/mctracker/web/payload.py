"""Cœur de Stats, sans serveur web : filtres -> JSON. Partagé par la fenêtre (`api.py`) et `mctime dashboard`
(`web/app.py`, seul module qui importe Flask, réservé au dev et absent de Grindmeter.exe)."""
from __future__ import annotations

import contextlib
import datetime as dt
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

from .. import stats
from ..store import Store
from . import data


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.lower() in ("1", "true", "yes", "on", "oui")


def _day(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def parse_range(args: Mapping[str, Any], now: float) -> tuple[float | None, float | None]:
    """Période des filtres de Stats (days / since / until inclus) -> [since, until). ValueError si invalide."""
    since = until = None
    if args.get("days"):
        n = max(1, int(args["days"]))
        since = stats.local_midnight(stats.day_of(now) - dt.timedelta(days=n - 1))
    if (d := _day(args.get("since"))):
        since = stats.local_midnight(d)
    if (d := _day(args.get("until"))):      # inclus
        until = stats.local_midnight(d + dt.timedelta(days=1))
    return since, until


def build_payload(open_store: Callable[[], "contextlib.AbstractContextManager[Store | None]"],
                  args: Mapping[str, Any], *, now: float, include_afk: bool = False,
                  demo: bool = False, server_colors: Iterable[str] | None = None,
                  aliases: "stats.Aliases | Callable[[], stats.Aliases] | None" = None
                  ) -> tuple[dict[str, Any], int]:
    """Cœur de `/api/dashboard`, partagé avec la fenêtre (pywebview) : (JSON, code HTTP)."""
    try:
        since, until = parse_range(args, now)
    except ValueError as exc:
        return {"error": f"paramètre invalide : {exc}", "code": "bad_filter"}, 400
    with open_store() as store:
        if store is None:
            return {"error": "Pas encore de données : le tracker n'a encore rien enregistré.", "code": "no_data"}, 404
        payload = data.build(
            store, since=since, until=until, now=now,
            instance=args.get("instance") or None, server=args.get("server") or None,
            include_afk=_bool(args.get("include_afk"), include_afk),
            demo=demo, server_colors=tuple(server_colors or ()),
            aliases=aliases() if callable(aliases) else aliases)
    payload["default_include_afk"] = include_afk
    return payload, 200


@contextmanager
def readonly_store(db_path: Path) -> Iterator[Store | None]:
    """Vraie base en lecture seule (None si elle n'existe pas encore)."""
    if not db_path.exists():
        yield None
        return
    store = Store(db_path, readonly=True)
    try:
        yield store
    finally:
        store.close()
