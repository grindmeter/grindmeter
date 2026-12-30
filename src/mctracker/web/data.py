"""Données du dashboard (PUR : pas de Flask) — un seul dictionnaire JSON par requête.

Mêmes définitions que la CLI (`stats`) : temps de jeu = SOLO + MULTI, AFK compté seulement
avec `include_afk`, file et menus à part, connexions = suites MULTI/QUEUE d'un même serveur.
Les durées sont en secondes ; le navigateur formate.
"""
from __future__ import annotations

import datetime as dt
import time
from collections import defaultdict
from typing import Any, Iterable

from .. import stats
from ..stats import MULTI, ONLINE, OTHER, QUEUE, SOLO, Slice, Totals
from ..store import Store

# Couleurs de serveur : seulement 3 teintes restent nettement distinctes entre elles et du
# bleu (solo), de l'orange (multi), du vert (file) et du gris (AFK / Autres) — validé en clair
# et en sombre. Elles vont aux serveurs de `[dashboard] server_colors`, sinon aux plus joués
# (tout l'historique) ; les autres sont regroupés en « Autres » (gris) dans l'évolution.
SERVER_COLORS = 3
RECENT_SESSIONS = 60
LIVE_MAX_AGE = 60        # heartbeat plus vieux : tracker arrêté, pas « en cours »


def granularity(first: dt.date, last: dt.date) -> str:
    span = (last - first).days + 1
    return "day" if span <= 62 else "week" if span <= 400 else "month"


def bucket_of(day: dt.date, gran: str) -> dt.date:
    if gran == "week":
        return day - dt.timedelta(days=day.weekday())
    if gran == "month":
        return day.replace(day=1)
    return day


def buckets(first: dt.date, last: dt.date, gran: str) -> list[dt.date]:
    out, d = [], bucket_of(first, gran)
    while d <= last:
        out.append(d)
        if gran == "day":
            d += dt.timedelta(days=1)
        elif gran == "week":
            d += dt.timedelta(days=7)
        else:
            d = (d + dt.timedelta(days=32)).replace(day=1)
    return out


def _fill_hours(hours: list[list[float]], pieces: Iterable[tuple[dt.date, Slice]], ia: bool) -> None:
    """Remplit la carte jour de semaine × heure (temps de jeu) sans fabriquer de tranches.
    Découpage aux heures locales pleines, restreint aux tranches qui comptent comme jeu."""
    fromts = dt.datetime.fromtimestamp
    hour = dt.timedelta(hours=1)
    for _, s in pieces:
        if s.state not in stats.PLAY or (s.afk == 1 and not ia):
            continue
        start, end = s.start, s.end
        while start < end:
            t = fromts(start)
            nxt = (t.replace(minute=0, second=0, microsecond=0) + hour).timestamp()
            stop = end if end < nxt else nxt
            hours[t.weekday()][t.hour] += stop - start
            start = stop


def _totals(t: Totals, ia: bool) -> dict[str, float]:
    return {
        "play": t.play(ia), "solo": t.state(SOLO, ia), "multi": t.state(MULTI, ia),
        "other": t.state(OTHER, ia), "afk_other": t.state(OTHER) - t.state(OTHER, False),
        "afk": t.afk, "afk_solo": t.state(SOLO) - t.state(SOLO, False),
        "afk_multi": t.state(MULTI) - t.state(MULTI, False),
        "queue": t.queue, "menu": t.menu, "total": t.total, "unknown_afk": t.unknown_afk,
        "sessions": len(t.sessions),
    }


def _color_order(all_slices: list[Slice]) -> tuple[list[str], list[str]]:
    """Ordre stable des couleurs (serveurs, instances) : temps total sur TOUT l'historique,
    pour qu'un filtre ne repeigne jamais un serveur."""
    srv = stats.by_server(all_slices)
    inst = stats.by_instance(all_slices)
    return (sorted(srv, key=lambda k: (-srv[k].total, k)),
            sorted(inst, key=lambda k: (-inst[k].total, k)))


def server_palette(order: list[str], pinned: Iterable[str] = ()) -> dict[str, int]:
    """Serveur -> couleur (0..SERVER_COLORS-1).

    `pinned` (config `[dashboard] server_colors`) : ces serveurs d'abord, dans l'ordre donné
    (nom exact, casse ignorée ; au-delà de SERVER_COLORS, ignorés). Un serveur réglé garde sa
    couleur même s'il n'a pas encore été joué. Places restantes : top automatique (`order`)."""
    by_fold = {name.casefold(): name for name in order}
    chosen: list[str] = []
    for name in pinned:
        name = by_fold.get(name.strip().casefold(), name.strip())
        if name and name.casefold() not in {c.casefold() for c in chosen}:
            chosen.append(name)
    chosen = chosen[:SERVER_COLORS]
    for name in order:
        if len(chosen) >= SERVER_COLORS:
            break
        if name not in chosen:
            chosen.append(name)
    return {name: i for i, name in enumerate(chosen)}


def _iso(d: dt.date) -> str:
    return d.isoformat()


def build(store: Store, *, since: float | None = None, until: float | None = None,
          instance: str | None = None, server: str | None = None, include_afk: bool = False,
          now: float | None = None, demo: bool = False,
          server_colors: Iterable[str] = (), aliases: stats.Aliases | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    ia = include_afk
    until = now if until is None else min(until, now)
    if since is None:
        history = stats.load(store, None, now, aliases)
        summary = None
        server_order, instance_order = _color_order(history)
        launchers = {s.instance: s.launcher for s in history}
        first_start = min(s.start for s in history) if history else None
        everything = history if until == now else stats.load(store, since, until, aliases)
    else:
        # période bornée : l'historique complet n'est résumé que par agrégats SQL (couleurs, lanceurs,
        # série), sans charger des centaines de milliers de tranches (voir docs/PERF.md)
        history = None
        summary = stats.history_summary(store, now, aliases, include_afk=ia, instance=instance, server=server)
        server_order, instance_order = summary.server_order, summary.instance_order
        launchers, first_start = summary.launchers, summary.first
        everything = stats.load(store, since, until, aliases)
    palette = server_palette(server_order, server_colors)
    by_instance_only = stats.filter_slices(everything, instance=instance)
    slices = stats.filter_slices(by_instance_only, server=server)

    if since is not None:
        first = stats.day_of(since)
    elif first_start is not None:
        first = stats.day_of(first_start)
    else:
        first = stats.day_of(now)
    last = stats.day_of(until - 1)
    if last < first:
        last = first
    gran = granularity(first, last)
    keys = buckets(first, last, gran)

    t = stats.totals(slices)
    totals = _totals(t, ia)
    nvisits = stats.visits(by_instance_only)
    shown_servers = {s.server for s in slices if s.state in ONLINE and s.server}
    totals["connections"] = sum(v for k, v in nvisits.items() if k in shown_servers)
    pieces = stats.split_days(slices)           # une seule découpe aux minuits, réutilisée partout
    daily = stats.per_day_pieces(pieces)
    played_days = sorted(d for d, x in daily.items() if x.play(ia) > 0)
    totals["played_days"] = len(played_days)
    totals["range_days"] = (last - first).days + 1

    # --- évolution : solo / multi / AFK (si exclu) / file ------------------------------
    series = {k: defaultdict(float) for k in ("solo", "multi", "other", "afk", "queue")}
    for day, s in pieces:
        b = bucket_of(day, gran)
        if s.state == QUEUE:
            series["queue"][b] += s.seconds
        elif s.state in stats.PLAY:
            if s.afk == 1 and not ia:
                series["afk"][b] += s.seconds
            else:
                series["solo" if s.state == SOLO else "multi" if s.state == MULTI else "other"][b] += s.seconds
    timeline = {"granularity": gran, "labels": [_iso(k) for k in keys],
                **{name: [round(v.get(k, 0.0)) for k in keys] for name, v in series.items()}}

    # --- calendrier (un carré par jour) et carte jour × heure --------------------------
    calendar = [{"date": _iso(first + dt.timedelta(days=i)),
                 "play": round(daily[first + dt.timedelta(days=i)].play(ia))
                 if first + dt.timedelta(days=i) in daily else 0}
                for i in range((last - first).days + 1)]
    hours = [[0.0] * 24 for _ in range(7)]
    _fill_hours(hours, pieces, ia)
    hours = [[round(v) for v in row] for row in hours]

    # --- répartitions ---------------------------------------------------------------
    inst_groups = stats.by_instance(slices)
    by_inst = [{"name": k, "launcher": launchers.get(k), "play": v.play(ia), "total": v.total,
                "color": instance_order.index(k) if k in instance_order else None}
               for k, v in sorted(inst_groups.items(), key=lambda kv: -kv[1].play(ia))]
    world_groups = stats.by_world(slices)
    by_world = [{"name": k, "play": v.state(SOLO, ia), "afk": v.state(SOLO) - v.state(SOLO, False)}
                for k, v in sorted(world_groups.items(), key=lambda kv: -kv[1].state(SOLO, ia))]

    # --- serveurs : détail + évolution ----------------------------------------------
    srv_groups = stats.by_server(slices)
    srv_days: dict[str, set[dt.date]] = defaultdict(set)
    srv_bounds: dict[str, list[float]] = {}
    srv_series: dict[str, dict[dt.date, float]] = defaultdict(lambda: defaultdict(float))
    for day, s in pieces:
        if s.state not in ONLINE or not s.server:
            continue
        srv_days[s.server].add(day)
        lo_hi = srv_bounds.setdefault(s.server, [s.start, s.end])
        lo_hi[0], lo_hi[1] = min(lo_hi[0], s.start), max(lo_hi[1], s.end)
        if s.state == MULTI and (ia or s.afk != 1):
            srv_series[s.server][bucket_of(day, gran)] += s.seconds
    servers = []
    for name, v in sorted(srv_groups.items(), key=lambda kv: -(kv[1].state(MULTI, ia) + kv[1].queue)):
        n = nvisits.get(name, 0)
        servers.append({
            "name": name, "color": palette.get(name),
            "play": v.state(MULTI, ia), "afk": v.state(MULTI) - v.state(MULTI, False),
            "unknown_afk": sum(sec for (st, afk), sec in v.by.items() if st == MULTI and afk is None),
            "queue": v.queue, "connections": n,
            "avg_connection": (v.state(MULTI, ia) + v.queue) / n if n else 0,
            "avg_queue": v.queue / n if n and v.queue else 0,
            "days": len(srv_days[name]), "first": srv_bounds[name][0], "last": srv_bounds[name][1],
            "sessions": len(v.sessions),
        })
    # un seul serveur affiché (filtre) : sa propre série, même sans couleur réservée
    top = [s["name"] for s in servers
           if s["color"] is not None or len(servers) == 1]
    server_evolution = {"labels": timeline["labels"], "granularity": gran, "series": [
        {"name": name, "color": palette.get(name),
         "values": [round(srv_series[name].get(k, 0.0)) for k in keys]} for name in top]}
    rest = [n for n in srv_series if n not in top]
    if rest:
        server_evolution["series"].append({"name": "Autres", "color": None, "values": [
            round(sum(srv_series[n].get(k, 0.0) for n in rest)) for k in keys]})

    # --- sessions -------------------------------------------------------------------
    per_session: dict[int, list[Slice]] = defaultdict(list)
    for s in slices:
        per_session[s.session_id].append(s)
    sess_rows = []
    for sid, ss in sorted(per_session.items(), key=lambda kv: -kv[1][0].start)[:RECENT_SESSIONS]:
        st = stats.totals(ss)
        places: list[str] = []
        for s in ss:
            p = s.server if s.state in ONLINE else s.world if s.state == SOLO else None
            if p and p not in places:
                places.append(p)
        if any(s.state == SOLO and not s.world for s in ss) and "(monde inconnu)" not in places:
            places.append("(monde inconnu)")
        sess_rows.append({
            "id": sid, "instance": ss[0].instance, "launcher": ss[0].launcher,
            "source": ss[0].source, "start": min(s.start for s in ss), "end": max(s.end for s in ss),
            "total": st.total, "play": st.play(ia), "solo": st.state(SOLO, ia),
            "multi": st.state(MULTI, ia), "afk": st.afk, "unknown_afk": st.unknown_afk,
            "queue": st.queue, "places": places,
        })

    # --- série, en cours --------------------------------------------------------------
    streak_days = (summary.played_days if summary is not None else
                   stats.played_days(stats.filter_slices(history, instance=instance, server=server), ia))
    current, longest = stats.streak(streak_days, stats.day_of(now))
    live = []
    for sess in store.open_sessions():
        if now - sess.heartbeat > LIVE_MAX_AGE:
            continue
        seg = store.open_segment(sess.id)
        if seg is not None:
            live.append({"instance": sess.instance, "state": seg.state, "server": seg.server,
                         "world": seg.world, "afk": seg.afk, "since": seg.start})

    return {
        "demo": demo, "now": now, "include_afk": ia,
        "range": {"since": since, "until": until, "first": _iso(first), "last": _iso(last)},
        "filters": {"instance": instance, "server": server},
        "options": {"instances": [{"name": k, "launcher": launchers.get(k),
                                   "color": instance_order.index(k)} for k in instance_order],
                    "servers": server_order},
        "totals": totals, "streak": {"current": current, "longest": longest},
        "timeline": timeline, "calendar": calendar, "hours": hours,
        "by_instance": by_inst, "by_world": by_world,
        "servers": servers, "server_evolution": server_evolution,
        "sessions": sess_rows, "live": live,
    }
