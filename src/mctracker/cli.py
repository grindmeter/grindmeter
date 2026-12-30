"""Commande `mctime` : consultation du temps de jeu.

    mctime                    aujourd'hui (= mctime today)
    mctime week               les 7 derniers jours, jour par jour
    mctime stats              tout l'historique (ou --days / --since / --until)
    mctime stats --server 2b2t
    mctime export -o temps.csv
    mctime dashboard          dashboard dans le navigateur (http://127.0.0.1:8765/)
    --demo                    sur une base de démonstration en mémoire (jamais la vraie base)
    --include-afk / --no-include-afk   compte (ou non) l'AFK dans le temps de jeu
                                       (défaut : [stats] include_afk de la config)
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from typing import Iterable, TextIO

from . import config, export, paths, stats
from .stats import Slice, Totals
from .store import Store

DAYS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
MONTHS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.",
          "nov.", "déc.")
DAY_NAMES = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTH_NAMES = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
               "septembre", "octobre", "novembre", "décembre")


def fmt(seconds: float) -> str:
    m = int(round(seconds / 60))
    return f"{m // 60}h{m % 60:02d}m"


def long_date(d: dt.date) -> str:
    return f"{DAY_NAMES[d.weekday()]} {d.day} {MONTH_NAMES[d.month - 1]}"


class Bars:
    """Barres horizontales ; repli ASCII si la console ne sait pas afficher les blocs."""

    def __init__(self, out: TextIO, width: int = 30):
        self.width = width
        enc = getattr(out, "encoding", None) or "ascii"
        try:
            "█▏".encode(enc)
            self.full, self.parts = "█", " ▏▎▍▌▋▊▉"
        except (UnicodeEncodeError, LookupError):
            self.full, self.parts = "#", " " * 8

    def __call__(self, value: float, vmax: float) -> str:
        if vmax <= 0 or value <= 0:
            return " " * self.width
        eighths = max(1, round(value / vmax * self.width * 8))
        full, rem = divmod(eighths, 8)
        bar = self.full * full + (self.parts[rem].strip() if rem else "")
        return bar.ljust(self.width)


class Report:
    def __init__(self, store: Store, include_afk: bool, out: TextIO | None = None,
                 now: float | None = None, aliases: stats.Aliases | None = None):
        self.store = store
        self.aliases = aliases
        self.include_afk = include_afk
        self.out = out or sys.stdout
        out = self.out
        self.now = time.time() if now is None else now
        self.bars = Bars(out)

    def p(self, text: str = "") -> None:
        print(text, file=self.out)

    # --- blocs ------------------------------------------------------------------------

    def summary(self, t: Totals) -> None:
        ia = self.include_afk
        solo, multi = t.state(stats.SOLO, ia), t.state(stats.MULTI, ia)
        other = t.state(stats.OTHER, ia)
        self.p(f"  Temps de jeu     {fmt(t.play(ia)):>8}   solo {fmt(solo)} · multi {fmt(multi)}"
               + (f" · non détaillé {fmt(other)}" if other else ""))
        if t.afk:
            note = "inclus dans le temps de jeu" if ia else "non compté (--include-afk pour l'inclure)"
            self.p(f"  AFK              {fmt(t.afk):>8}   {note}")
        if t.queue:
            self.p(f"  File d'attente   {fmt(t.queue):>8}")
        if t.menu:
            self.p(f"  Menus            {fmt(t.menu):>8}")
        n = len(t.sessions)
        self.p(f"  Jeu lancé        {fmt(t.total):>8}   {n} session{'s' if n > 1 else ''}")
        if t.unknown_afk >= 60:
            self.p(f"  (dont {fmt(t.unknown_afk)} de jeu sans info AFK : jeu lancé avant le tracker ou import)")

    def servers(self, slices: list[Slice], limit: int | None = None) -> None:
        groups = stats.by_server(slices)
        if not groups:
            return
        ia = self.include_afk
        nvisits = stats.visits(slices)
        rows = sorted(groups.items(), key=lambda kv: -(kv[1].state(stats.MULTI, ia) + kv[1].queue))
        width = max(18, *(len(k) for k, _ in rows[:limit])) + 2
        self.p()
        self.p(f"  {'Par serveur':<{width}}  {'jeu':>8} {'AFK':>8} {'file':>8}  connexions")
        for name, t in rows[:limit]:
            afk = fmt(t.state(stats.MULTI) - t.state(stats.MULTI, False))
            self.p(f"    {name:<{width - 2}}  {fmt(t.state(stats.MULTI, ia)):>8} {afk:>8} "
                   f"{fmt(t.queue):>8}  {nvisits.get(name, 0):>10}")
        if limit and len(rows) > limit:
            self.p(f"    … {len(rows) - limit} autre(s) (mctime stats pour tout voir)")

    def worlds(self, slices: list[Slice], limit: int | None = None) -> None:
        groups = stats.by_world(slices)
        if not groups:
            return
        ia = self.include_afk
        rows = sorted(groups.items(), key=lambda kv: -kv[1].state(stats.SOLO, ia))
        width = max(18, *(len(k) for k, _ in rows[:limit])) + 2
        self.p()
        self.p(f"  {'Par monde (solo)':<{width}}  {'jeu':>8}")
        for name, t in rows[:limit]:
            self.p(f"    {name:<{width - 2}}  {fmt(t.state(stats.SOLO, ia)):>8}")
        if limit and len(rows) > limit:
            self.p(f"    … {len(rows) - limit} autre(s)")

    def instances(self, slices: list[Slice]) -> None:
        groups = stats.by_instance(slices)
        if len(groups) < 2:
            return
        ia = self.include_afk
        launchers = {s.instance: s.launcher for s in slices}
        rows = sorted(groups.items(), key=lambda kv: -kv[1].play(ia))
        labels = {k: f"{k} [{launchers.get(k) or '?'}]" for k, _ in rows}
        width = max(18, *(len(v) for v in labels.values())) + 2
        self.p()
        self.p(f"  {'Par instance':<{width}}  {'jeu':>8} {'lancé':>8}")
        for name, t in rows:
            self.p(f"    {labels[name]:<{width - 2}}  {fmt(t.play(ia)):>8} {fmt(t.total):>8}")

    def evolution(self, slices: list[Slice], since: float | None, until: float) -> None:
        ia = self.include_afk
        first = stats.day_of(since) if since is not None else (
            stats.day_of(min(s.start for s in slices)) if slices else stats.day_of(until))
        last = stats.day_of(until - 1)
        if (last - first).days <= 31:
            data = stats.per_day(slices)
            keys = [first + dt.timedelta(days=i) for i in range((last - first).days + 1)]
            label = lambda d: f"{DAYS[d.weekday()]} {d:%d/%m}"
        else:
            data = stats.per_month(slices)
            keys, d = [], first.replace(day=1)
            while d <= last:
                keys.append(d)
                d = (d + dt.timedelta(days=32)).replace(day=1)
            label = lambda d: f"{MONTHS[d.month - 1]:<5} {d.year}"
        values = {k: (data[k].play(ia) if k in data else 0.0) for k in keys}
        vmax = max(values.values(), default=0.0)
        self.p()
        for k in keys:
            v = values[k]
            self.p(f"  {label(k):<11} {self.bars(v, vmax)} {fmt(v) if v else '':>8}")

    def live(self) -> None:
        for sess in self.store.open_sessions():
            if self.now - sess.heartbeat > 60:
                continue  # tracker arrêté : sera réparé au prochain démarrage
            seg = self.store.open_segment(sess.id)
            if seg is None:
                continue
            where = " ".join(x for x in (seg.state, seg.server or seg.world) if x)
            afk = ", AFK" if seg.afk else ""
            self.p(f"  ● en cours : {sess.instance} — {where}{afk} depuis "
                   f"{time.strftime('%H:%M', time.localtime(seg.start))}")

    # --- vues -------------------------------------------------------------------------

    def today(self, day: dt.date | None = None) -> None:
        day = day or stats.day_of(self.now)
        lo, hi = stats.local_midnight(day), stats.local_midnight(day + dt.timedelta(days=1))
        slices = stats.load(self.store, lo, hi, self.aliases)
        self.p(f"Aujourd'hui — {long_date(day)}" if day == stats.day_of(self.now) else long_date(day).capitalize())
        if not slices:
            self.p("  Rien de joué.")
            return
        self.summary(stats.totals(slices))
        self.servers(slices)
        self.worlds(slices)
        self.instances(slices)
        if day == stats.day_of(self.now):
            self.p()
            self.live()

    def week(self, days: int = 7) -> None:
        today = stats.day_of(self.now)
        first = today - dt.timedelta(days=days - 1)
        lo, hi = stats.local_midnight(first), stats.local_midnight(today + dt.timedelta(days=1))
        slices = stats.load(self.store, lo, hi, self.aliases)
        afk_note = "AFK inclus" if self.include_afk else "AFK exclu"
        self.p(f"{days} derniers jours — temps de jeu ({afk_note})")
        self.evolution(slices, lo, hi)
        t = stats.totals(slices)
        self.p()
        self.summary(t)
        self.p(f"  Moyenne          {fmt(t.play(self.include_afk) / days):>8}   par jour")
        self.servers(slices, limit=5)
        self.worlds(slices, limit=5)
        self.instances(slices)
        self.streak()

    def streak(self) -> None:
        days = stats.played_days(stats.load(self.store, aliases=self.aliases), self.include_afk)
        current, longest = stats.streak(days, stats.day_of(self.now))
        if longest:
            self.p()
            self.p(f"  Série : {current} jour(s) d'affilée (record : {longest})")

    def range_stats(self, since: float | None, until: float | None, *, server: str | None,
                    instance: str | None) -> int:
        until = until if until is not None else self.now
        everything = stats.load(self.store, since, until, self.aliases)
        slices = stats.filter_slices(everything, server=server, instance=instance)
        title = "Tout l'historique" if since is None else (
            f"Du {stats.day_of(since):%d/%m/%Y} au {stats.day_of(until - 1):%d/%m/%Y}")
        if server:
            names = sorted({s.server for s in slices if s.server})
            if not names:
                self.p(f"Aucun serveur ne correspond à « {server} ».")
                return 1
            title += " — serveur " + ", ".join(names)
        if instance:
            title += f" — instance « {instance} »"
        self.p(title)
        if not slices:
            self.p("  Rien de joué.")
            return 0
        t = stats.totals(slices)
        self.summary(t)
        if server:
            nvisits = stats.visits(stats.filter_slices(everything, instance=instance))
            n = sum(v for k, v in nvisits.items() if k in {s.server for s in slices})
            first, last = min(s.start for s in slices), max(s.end for s in slices)
            self.p(f"  Connexions       {n:>8}   première {time.strftime('%d/%m/%Y', time.localtime(first))}"
                   f", dernière {time.strftime('%d/%m/%Y', time.localtime(last))}")
            if n:
                self.p(f"  Durée moyenne    {fmt((t.state(stats.MULTI, self.include_afk) + t.queue) / n):>8}"
                       "   par connexion (file comprise)")
        else:
            self.servers(slices)
            self.worlds(slices, limit=15)
            self.instances(slices)
        self.evolution(slices, since, until)
        return 0


# --- export ---------------------------------------------------------------------------

CSV_COLUMNS = export.CSV_COLUMNS


def export_csv(slices: Iterable[Slice], out: TextIO, sep: str = ";") -> int:
    """Une ligne par segment, découpée aux minuits (colonne `date` = jour local). Voir `export`."""
    return export.write_csv(slices, out, sep)


# --- arguments --------------------------------------------------------------------------

def _date(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        try:
            return dt.datetime.strptime(text, "%d/%m/%Y").date()
        except ValueError:
            raise argparse.ArgumentTypeError(f"date invalide : {text} (AAAA-MM-JJ ou JJ/MM/AAAA)")


def _range(args: argparse.Namespace, now: float) -> tuple[float | None, float | None]:
    since = until = None
    if getattr(args, "days", None):
        since = stats.local_midnight(stats.day_of(now) - dt.timedelta(days=args.days - 1))
    if getattr(args, "since", None):
        since = stats.local_midnight(args.since)
    if getattr(args, "until", None):  # inclus
        until = stats.local_midnight(args.until + dt.timedelta(days=1))
    return since, until


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--include-afk", action=argparse.BooleanOptionalAction, default=argparse.SUPPRESS,
                        help="compter le temps AFK dans le temps de jeu (défaut : config)")
    common.add_argument("--demo", action="store_true", default=argparse.SUPPRESS,
                        help="base de démonstration en mémoire (la vraie base n'est pas ouverte)")
    rng = argparse.ArgumentParser(add_help=False)
    rng.add_argument("--days", type=int, help="les N derniers jours (aujourd'hui compris)")
    rng.add_argument("--since", type=_date, help="depuis cette date (AAAA-MM-JJ)")
    rng.add_argument("--until", type=_date, help="jusqu'à cette date incluse")

    parser = argparse.ArgumentParser(prog="mctime", parents=[common],
                                     description="Temps de jeu Minecraft (MC Playtime Tracker)")
    sub = parser.add_subparsers(dest="cmd")
    p_today = sub.add_parser("today", parents=[common], help="aujourd'hui (par défaut)")
    p_today.add_argument("--date", type=_date, help="un autre jour")
    p_week = sub.add_parser("week", parents=[common], help="les 7 derniers jours")
    p_week.add_argument("-n", "--days", type=int, default=7, help="nombre de jours (défaut 7)")
    p_stats = sub.add_parser("stats", parents=[common, rng], help="totaux sur une période")
    p_stats.add_argument("--server", help="détail d'un serveur (sous-chaîne, ex. 2b2t)")
    p_stats.add_argument("--instance", help="limiter à une instance (sous-chaîne)")
    p_dash = sub.add_parser("dashboard", parents=[common], help="dashboard local dans le navigateur")
    p_dash.add_argument("--host", help="adresse d'écoute (défaut : config, 127.0.0.1)")
    p_dash.add_argument("--port", type=int, help="port (défaut : config, 8765 ; démo : +1)")
    p_dash.add_argument("--no-browser", action="store_true", help="ne pas ouvrir le navigateur")
    p_exp = sub.add_parser("export", parents=[common, rng], help="export CSV des segments")
    p_exp.add_argument("format", nargs="?", default="csv", choices=["csv"])
    p_exp.add_argument("-o", "--output", help="fichier de sortie (défaut : console)")
    p_exp.add_argument("--sep", default=";", help="séparateur (défaut « ; », pour Excel en français)")
    p_exp.add_argument("--server")
    p_exp.add_argument("--instance")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    args = build_parser().parse_args(argv)
    cfg = config.load()
    include_afk = getattr(args, "include_afk", None)
    if include_afk is None:
        include_afk = bool(cfg.get("stats", {}).get("include_afk", False))

    demo = bool(getattr(args, "demo", False))
    if args.cmd == "dashboard":
        return _dashboard(args, cfg, include_afk, demo)

    path = paths.db_file()
    if demo:
        from . import demo as demo_mod
        store = demo_mod.demo_store()
        print("(démo : données fictives, générées en mémoire)")
    elif not path.exists():
        print(f"Pas encore de données ({path}). Le tracker (`mctracker run`) tourne-t-il ?")
        return 1
    else:
        store = Store(path, readonly=True)
    try:
        aliases = stats.aliases_from_cfg(cfg)
        report = Report(store, include_afk, aliases=aliases)
        cmd = args.cmd or "today"
        if cmd == "today":
            day = getattr(args, "date", None)
            report.today(day)
        elif cmd == "week":
            report.week(max(1, args.days))
        elif cmd == "stats":
            since, until = _range(args, report.now)
            return report.range_stats(since, until, server=args.server, instance=args.instance)
        elif cmd == "export":
            since, until = _range(args, report.now)
            slices = stats.filter_slices(stats.load(store, since, until, aliases),
                                         server=args.server, instance=args.instance)
            if args.output:
                # utf-8-sig : Excel reconnaît l'UTF-8 (accents des noms de mondes)
                with open(args.output, "w", encoding="utf-8-sig", newline="") as fh:
                    n = export_csv(slices, fh, args.sep)
                print(f"{n} ligne(s) écrite(s) dans {args.output}")
            else:
                export_csv(slices, sys.stdout, args.sep)
        return 0
    finally:
        store.close()


def _dashboard(args: argparse.Namespace, cfg: dict, include_afk: bool, demo: bool) -> int:
    try:
        from .web import app as web
    except ImportError as exc:  # Flask absent
        print(f"Dashboard indisponible ({exc}). Installer : pip install -e .[dev]")
        return 1
    dcfg = cfg.get("dashboard", {})
    host = args.host or dcfg.get("host", "127.0.0.1")
    port = args.port or int(dcfg.get("port", 8765)) + (1 if demo else 0)
    colors = dcfg.get("server_colors", [])
    if not isinstance(colors, list) or not all(isinstance(c, str) for c in colors):
        print("Config : [dashboard] server_colors doit être une liste de noms de serveurs.")
        return 1
    if demo:
        from . import demo as demo_mod
        application = web.create_app(demo_store=demo_mod.demo_store(), include_afk=include_afk,
                                     server_colors=colors, aliases=stats.aliases_from_cfg(cfg))
        print("Démo : données fictives générées en mémoire, la vraie base n'est pas ouverte.")
    else:
        application = web.create_app(db_path=paths.db_file(), include_afk=include_afk,
                                     server_colors=colors,
                                     aliases=lambda: stats.aliases_from_cfg(config.load()))
    try:
        web.serve(application, host, port, open_browser=not args.no_browser)
    except OSError as exc:
        print(f"Impossible d'écouter sur {host}:{port} ({exc}). Déjà lancé ? Sinon : --port")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
