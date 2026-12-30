"""Commande `mctracker` : service de suivi (`run`) et outils de diagnostic."""
from __future__ import annotations

import argparse
import gzip
import logging
import signal
import sys
import time
from pathlib import Path

import psutil

from . import config, logsetup, paths
from .discovery import InstanceResolver, discover
from .detect import GameProcess, ProcessScanner
from .singleton import AlreadyRunning, SingleInstance
from .store import Store
from .tracker import Tracker
from .watch import Observer


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def _print_proc(gp: GameProcess, prefix: str = "  ") -> None:
    print(f"{prefix}pid {gp.pid:<6} {gp.label()}")
    print(f"{prefix}           gameDir : {gp.game_dir or '(instance inconnue)'}")


def cmd_instances(cfg: dict, args: argparse.Namespace) -> int:
    resolver = InstanceResolver(cfg)
    instances = discover(cfg, resolver)
    if not instances:
        print("Aucune instance trouvée.")
        return 1
    width = max(len(i.name) for i in instances)
    for inst in sorted(instances, key=lambda i: (i.launcher, i.name.lower())):
        print(f"  {inst.launcher:<11} {inst.name:<{width}}  {inst.game_dir}")
    print(f"\n{len(instances)} instance(s).")
    return 0


def cmd_scan(cfg: dict, args: argparse.Namespace) -> int:
    scanner = ProcessScanner(cfg, InstanceResolver(cfg))
    if not args.watch:
        t0 = time.perf_counter()
        procs = scanner.scan(final=True)
        dt = (time.perf_counter() - t0) * 1000
        if not procs:
            print("Aucun Minecraft Java en cours.")
        for gp in procs:
            _print_proc(gp)
        print(f"(scan en {dt:.0f} ms)")
        return 0

    interval = args.interval or cfg["tracker"]["poll_interval"]
    me = psutil.Process()
    cpu0, t_start = sum(me.cpu_times()[:2]), time.monotonic()
    known: dict[int, GameProcess] = {}
    print(f"Surveillance toutes les {interval}s (Ctrl+C pour arrêter)…")
    try:
        while True:
            t0 = time.perf_counter()
            current = {gp.pid: gp for gp in scanner.scan()}
            dt = (time.perf_counter() - t0) * 1000
            now = time.strftime("%H:%M:%S")
            for pid, gp in current.items():
                if pid not in known:
                    print(f"[{now}] + démarré")
                    _print_proc(gp)
            for pid, gp in known.items():
                if pid not in current:
                    print(f"[{now}] - arrêté  pid {pid} {gp.instance_name} "
                          f"(ouvert {_fmt_duration(time.time() - gp.create_time)})")
            known = current
            if args.verbose:
                cpu = sum(me.cpu_times()[:2]) - cpu0
                elapsed = time.monotonic() - t_start
                print(f"[{now}] {len(current)} instance(s), scan {dt:.0f} ms, "
                      f"CPU moyen du tracker {100 * cpu / max(elapsed, 1e-9) / (psutil.cpu_count() or 1):.2f} %")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nArrêt.")
    return 0


def auto_importer(cfg: dict, store: Store):
    """Import auto des nouveaux logs, appelé par le tracker (dans son thread)."""
    from . import importer as imp
    importer = imp.Importer(cfg)
    return lambda: imp.auto_import(store, importer)


def cmd_run(cfg: dict, args: argparse.Namespace) -> int:
    log = logging.getLogger("mctracker")
    lock = SingleInstance(paths.lock_file())
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    store = Store(paths.db_file())
    interval = args.interval or cfg["tracker"]["poll_interval"]
    scanner = ProcessScanner(cfg, InstanceResolver(cfg))
    tracker = Tracker(store, scanner.scan, interval=interval,
                      gap_factor=cfg["tracker"].get("gap_factor", 3), observer=Observer(cfg),
                      importer=auto_importer(cfg, store))
    # Ctrl+C, fermeture de la console, arrêt de Windows : arrêt propre
    for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)):
        if sig is not None:
            signal.signal(sig, lambda *_: tracker.stop())
    log.info("Tracker démarré (intervalle %ss, base %s)", interval, paths.db_file())
    print(f"Suivi en cours toutes les {interval}s — base {paths.db_file()} (Ctrl+C pour arrêter)")
    try:
        tracker.run()
    finally:
        store.close()
        lock.release()
        log.info("Tracker arrêté")
    print("Arrêt : sessions ouvertes fermées.")
    return 0


def _fmt_ts(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts is not None else "…"


def cmd_sessions(cfg: dict, args: argparse.Namespace) -> int:
    path = paths.db_file()
    if not path.exists():
        print(f"Pas encore de base ({path}). Lance `mctracker run`.")
        return 1
    store = Store(path)
    try:
        rows = store.recent_sessions(args.n)
        if not rows:
            print("Aucune session enregistrée.")
        now = time.time()
        for s in reversed(rows):
            ongoing = s.end is None
            dur = store.tracked_seconds(s.id, now if ongoing else None)
            end = "en cours" if ongoing else _fmt_ts(s.end)[11:]
            print(f"  #{s.id:<4} {_fmt_ts(s.start)} → {end:<8}  {_fmt_duration(dur):>10}  "
                  f"{s.instance} [{s.launcher}]  pid {s.pid}")
            if args.segments:
                for seg in store.segments(s.id):
                    seg_end = _fmt_ts(seg.end)[11:] if seg.end is not None else "…"
                    seg_dur = (seg.end if seg.end is not None else (now if ongoing else s.heartbeat)) - seg.start
                    afk = " AFK" if seg.afk else ("  ? " if seg.afk is None else "    ")
                    print(f"           {seg.state:<5} {_fmt_ts(seg.start)[11:]} → {seg_end:<8} "
                          f"{_fmt_duration(seg_dur):>10}{afk}  {seg.server or seg.world or ''}")
            if ongoing:
                print(f"           dernier heartbeat : {_fmt_ts(s.heartbeat)}")
    finally:
        store.close()
    return 0


def cmd_parse(cfg: dict, args: argparse.Namespace) -> int:
    """Rejoue un fichier de log (latest.log ou .log.gz) : événements et états (mode log seul)."""
    from .logparser import LogParser, Timeline
    from .state import StateMachine

    path = Path(args.file)
    opener = gzip.open if path.suffix == ".gz" else open
    parser = LogParser(cfg.get("logs", {}).get("events", {}))
    timeline = Timeline(time.mktime(time.strptime("2000-01-01", "%Y-%m-%d")))
    sm = StateMachine()
    totals: dict[str, float] = {}
    last_at, last_state = None, sm.status
    with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
        for ev in parser.parse(fh):
            at = timeline.resolve(ev.tod)
            hms = time.strftime("%H:%M:%S", time.localtime(at))
            if args.events:
                shown = {k: v for k, v in ev.data.items() if k != "reason"} if not args.verbose else ev.data
                print(f"  {hms}  {ev.kind:<11} {shown or ''}")
            for ch in sm.feed(ev.kind, ev.data, at, log_only=True):
                if last_at is not None:
                    key = " ".join(x for x in (last_state.state, last_state.server) if x)
                    totals[key] = totals.get(key, 0.0) + ch.at - last_at
                last_at, last_state = ch.at, ch.status
                st = ch.status
                print(f"{time.strftime('%H:%M:%S', time.localtime(ch.at))}  -> {st.state:<5} "
                      f"{st.server or st.world or ''}")
    if totals:
        print("\nDurées (log seul, jusqu'au dernier changement) :")
        for key, sec in sorted(totals.items(), key=lambda kv: -kv[1]):
            print(f"  {_fmt_duration(sec):>10}  {key}")
    return 0


def _import_report(cfg: dict, importer, plan, *, verbose: bool, out=None) -> None:
    """Résumé d'un plan d'import : fichiers, sessions, période, totaux par instance/serveur.
    Les totaux sont calculés par les mêmes fonctions que `mctime`, sur une base en mémoire."""
    from collections import Counter

    from . import stats
    from .cli import Report, fmt

    out = out or sys.stdout

    def p(text: str = "") -> None:
        print(text, file=out)

    st = Counter(fr.status for fr in plan.files)
    p(f"Fichiers de log : {len(plan.files) + plan.known + plan.waiting} dans {plan.dirs} instance(s)")
    p(f"  nouveaux examinés      {len(plan.files):>5}")
    p(f"    dont à importer      {st['imported']:>5}")
    p(f"    déjà couverts        {st['covered']:>5}   (parties déjà suivies en live ou importées)")
    if st["empty"]:
        p(f"    vides                {st['empty']:>5}")
    if st["unreadable"]:
        p(f"    illisibles           {st['unreadable']:>5}   (gzip corrompu)")
    damaged = [fr for fr in plan.files if fr.error and fr.status != "unreadable"]
    if damaged:
        p(f"    abîmés (lus en partie) {len(damaged):>3}")
    p(f"  déjà examinés          {plan.known:>5}")
    if plan.waiting:
        p(f"  pour plus tard         {plan.waiting:>5}   (jeu en cours ou fichier tout récent)")
    for fr in plan.files:
        if fr.error:
            p(f"    ! {fr.file.path} : {fr.error}")
    if not plan.sessions:
        p("\nAucune session à importer.")
        return
    mem = Store(":memory:")
    try:
        importer.apply(mem, plan)
        aliases = stats.aliases_from_cfg(cfg)
        slices = stats.load(mem, aliases=aliases)
        first = min(s.start for s in plan.sessions)
        last = max(s.end for s in plan.sessions)
        p(f"\nSessions : {len(plan.sessions)}, du {_fmt_ts(first)[:16]} au {_fmt_ts(last)[:16]}")
        include_afk = bool(cfg.get("stats", {}).get("include_afk", False))
        rep = Report(mem, include_afk, out=out, aliases=aliases)
        rep.summary(stats.totals(slices))
        if plan.silence:
            mode = importer.silence_mode
            p(f"  (silences de plus de {importer.silence / 60:.0f} min sans aucune ligne de log : "
              f"{fmt(plan.silence)}, comptés en AFK — [import] silence = \"{mode}\")")
        groups = stats.by_instance(slices)
        launchers = {s.instance: s.launcher for s in slices}
        nsess = Counter(s.instance for s in plan.sessions)
        rows = sorted(groups.items(), key=lambda kv: -kv[1].total)
        labels = {k: f"{k} [{launchers.get(k) or '?'}]" for k, _ in rows}
        width = max(18, *(len(v) for v in labels.values())) + 2
        p()
        p(f"  {'Par instance':<{width}}  {'sessions':>8} {'jeu':>8} {'lancé':>8}  période")
        for name, t in rows:
            mine = [s for s in plan.sessions if s.instance == name]
            period = f"{_fmt_ts(min(s.start for s in mine))[:10]} → {_fmt_ts(max(s.end for s in mine))[:10]}"
            p(f"    {labels[name]:<{width - 2}}  {nsess[name]:>8} {fmt(t.play(include_afk)):>8} "
              f"{fmt(t.total):>8}  {period}")
        rep.servers(slices)
        rep.worlds(slices, limit=10)
        if verbose:
            p("\nSessions :")
            for s in sorted(plan.sessions, key=lambda s: s.start):
                dur = s.end - s.start
                p(f"  {_fmt_ts(s.start)} → {_fmt_ts(s.end)[11:]}  {_fmt_duration(dur):>10}  "
                  f"{s.instance}  ({', '.join(s.files)})")
                for st_, srv, world, afk, a, b in s.segments:
                    flag = " AFK" if afk == 1 else "    "
                    p(f"      {st_:<5} {_fmt_ts(a)[11:]} → {_fmt_ts(b)[11:]} {_fmt_duration(b - a):>10}"
                      f"{flag}  {srv or world or ''}")
    finally:
        mem.close()


def cmd_import(cfg: dict, args: argparse.Namespace) -> int:
    """Import des anciens logs. --dry-run : montre ce qui serait importé, n'écrit rien."""
    from . import importer as imp

    path = paths.db_file()
    importer = imp.Importer(cfg)
    if args.dry_run:
        if path.exists():
            store = Store(path, readonly=True)
        else:
            store = Store(":memory:")
        try:
            plan = importer.plan(store)
        finally:
            store.close()
        print("SIMULATION : rien n'est écrit (relancer sans --dry-run pour importer).\n")
        _import_report(cfg, importer, plan, verbose=args.verbose)
        return 0
    store = Store(path)
    try:
        plan = importer.plan(store)
        _import_report(cfg, importer, plan, verbose=args.verbose)
        if not plan.files:
            print("\nRien de nouveau.")
            return 0
        if plan.sessions:
            dest = imp.backup(store)
            print(f"\nSauvegarde de la base : {dest}")
        added = importer.apply(store, plan)
        logging.getLogger("mctracker").info("Import manuel : %d session(s) ajoutée(s)", added)
        print(f"Import terminé : {added} session(s) ajoutée(s), {len(plan.files)} fichier(s) "
              "marqués comme examinés.")
        if importer.auto:
            print("L'import automatique au démarrage du tracker est maintenant actif.")
    finally:
        store.close()
    return 0


def cmd_probe(cfg: dict, args: argparse.Namespace) -> int:
    from . import probe
    fh = open(args.out, "w", encoding="utf-8", newline="\n") if args.out else None
    try:
        if args.watch:
            def emit(line: str) -> None:
                print(line, flush=True)
                if fh:
                    fh.write(line + "\n")
                    fh.flush()          # lisible pendant la surveillance, même interrompue
            probe.watch(cfg, args.interval or 2.0, out=emit)
            return 0
        text = probe.report(cfg)
        print(text)
        if fh:
            fh.write(text + "\n")
        return 0
    finally:
        if fh:
            fh.close()


def cmd_tray(cfg: dict, args: argparse.Namespace) -> int:
    from . import tray
    return tray.main(cfg, at_login=args.at_login)


def _launch_tray() -> None:
    """Lance le tray détaché, sans console (pythonw)."""
    import subprocess

    from . import autostart
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    subprocess.Popen(autostart.launch_args(), creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)


def _autostart_status(reg) -> None:
    from . import autostart
    from .singleton import is_running

    cfg = config.load()
    current = autostart.registered(reg)
    print(f"Config ({paths.config_file()}) : autostart = "
          f"{'true' if autostart.configured(cfg) else 'false'}")
    if current is None:
        print("Registre : pas de démarrage auto")
    else:
        print(f"Registre : {current}")
        if current != autostart.command():
            print("  (commande différente de celle de ce venv : `mctracker autostart on` la corrige)")
        if autostart.disabled_in_task_manager(reg):
            print("  ATTENTION : désactivé dans le Gestionnaire des tâches > Applications de démarrage")
    print(f"Tracker en cours : {'oui' if is_running(paths.lock_file()) else 'non'}")


def cmd_autostart(cfg: dict, args: argparse.Namespace) -> int:
    from . import autostart
    try:
        reg = autostart.default_registry()
    except RuntimeError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    if args.action in ("on", "off"):
        done = autostart.apply(args.action == "on", reg)
        print(f"Démarrage auto {done} (config et registre).")
    _autostart_status(reg)
    return 0


def cmd_install(cfg: dict, args: argparse.Namespace) -> int:
    """Une fois après `pip install` : démarrage auto activé + tracker lancé tout de suite."""
    from . import autostart
    from .singleton import is_running
    try:
        reg = autostart.default_registry()
    except RuntimeError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    if not paths.config_file().exists():
        config.load(paths.config_file(), create=True)
        print(f"Config créée : {paths.config_file()}")
    done = autostart.apply(True, reg)
    print(f"Démarrage auto avec Windows : {done}.")
    if is_running(paths.lock_file()):
        print("Le tracker tourne déjà (icône dans la zone de notification).")
    else:
        _launch_tray()
        print("Tracker lancé en arrière-plan : icône dans la zone de notification "
              "(flèche ^ de la barre des tâches si elle est masquée).")
    return 0


def _exists(path) -> str:
    return "(existe)" if path.exists() else "(absent)"


def cmd_config(cfg: dict, args: argparse.Namespace) -> int:
    from . import settings
    path = paths.settings_file()
    if args.init and not path.exists():
        settings.Settings()                      # migre config.toml si présent
        if not path.exists():
            settings.Settings().update(schema=settings.SCHEMA)
        print(f"Réglages créés : {path}")
    print(f"Réglages : {path} {_exists(path)}" if path.exists() else
          f"Réglages : {path} (absent, valeurs par défaut)")
    print(f"config.toml (avancé / source de migration) : {paths.config_file()} "
          f"{_exists(paths.config_file())}")
    print(f"Données : {paths.data_dir()}")
    print(f"Base : {paths.db_file()}")
    print(f"Log interne : {paths.log_file()}")
    print("v0.1 (lecture seule, jamais modifiée) :")
    print(f"  config : {paths.legacy_config_file()} {_exists(paths.legacy_config_file())}")
    print(f"  base   : {paths.legacy_db_file()} {_exists(paths.legacy_db_file())}")
    print(f"  verrou : {paths.legacy_lock_file()} {_exists(paths.legacy_lock_file())}")
    return 0


def _early(argv: list[str]) -> int | None:
    """`--version` / `--selftest [--out FICHIER]` : avant toute config, journal ou écriture disque.
    L'exe gelé n'a pas de console (windowed) : `--out` écrit le résultat dans un fichier."""
    if not argv or argv[0] not in ("--version", "--selftest"):
        return None
    from . import selftest
    ok, text = True, selftest.version_line()
    if argv[0] == "--selftest":
        ok, info = selftest.run()
        text = selftest.report(ok, info)
    if sys.stdout is not None:
        print(text)
    if "--out" in argv and argv.index("--out") + 1 < len(argv):
        with open(argv[argv.index("--out") + 1], "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    early = _early(list(sys.argv[1:] if argv is None else argv))
    if early is not None:
        return early
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    parser = argparse.ArgumentParser(prog="mctracker", description="MC Playtime Tracker")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_scan = sub.add_parser("scan", help="liste les Minecraft Java en cours")
    p_scan.add_argument("--watch", action="store_true", help="surveille en continu")
    p_scan.add_argument("--interval", type=float, help="secondes entre deux scans")
    p_scan.add_argument("-v", "--verbose", action="store_true", help="affiche coût du scan et CPU")
    p_run = sub.add_parser("run", help="lance le suivi (enregistre les sessions)")
    p_run.add_argument("--interval", type=float, help="secondes entre deux cycles")
    p_run.add_argument("-v", "--verbose", action="store_true", help="log aussi dans la console")
    p_ses = sub.add_parser("sessions", help="dernières sessions enregistrées")
    p_ses.add_argument("-n", type=int, default=20, help="nombre de sessions (défaut 20)")
    p_ses.add_argument("-s", "--segments", action="store_true", help="détaille les segments")
    sub.add_parser("instances", help="liste les dossiers d'instances détectés")
    p_parse = sub.add_parser("parse", help="rejoue un fichier de log (validation des patterns)")
    p_parse.add_argument("file", help="latest.log ou AAAA-MM-JJ-N.log.gz")
    p_parse.add_argument("-e", "--events", action="store_true", help="affiche aussi chaque événement")
    p_parse.add_argument("-v", "--verbose", action="store_true", help="avec la raison des déconnexions")
    p_imp = sub.add_parser("import", help="importe l'historique (anciens logs du jeu)")
    p_imp.add_argument("--dry-run", action="store_true",
                       help="montre ce qui serait importé, sans rien écrire")
    p_imp.add_argument("-v", "--verbose", action="store_true", help="détaille chaque session")
    p_probe = sub.add_parser("probe", help="(dev) rapport de la détection (sans ligne de commande)")
    p_probe.add_argument("--watch", action="store_true",
                         help="suit les lancements : délai d'apparition de la fenêtre et du log")
    p_probe.add_argument("--interval", type=float, help="secondes entre deux relevés (défaut 2)")
    p_probe.add_argument("--out", metavar="FICHIER",
                         help="écrit aussi le rapport dans ce fichier, en UTF-8")
    p_tray = sub.add_parser("tray", help="suivi en arrière-plan avec icône (sans console via pythonw)")
    p_tray.add_argument("--at-login", action="store_true",
                        help="lancé par le démarrage de Windows (s'arrête si autostart = false)")
    sub.add_parser("install", help="active le démarrage auto et lance le tracker en arrière-plan")
    p_auto = sub.add_parser("autostart", help="démarrage auto avec Windows : on, off ou état")
    p_auto.add_argument("action", nargs="?", choices=("on", "off", "status"), default="status")
    p_cfg = sub.add_parser("config", help="emplacements des fichiers")
    p_cfg.add_argument("--init", action="store_true", help="crée la config par défaut")
    args = parser.parse_args(argv)

    cfg = config.load()
    logsetup.setup(cfg, paths.log_file(), console=getattr(args, "verbose", False) and args.cmd == "run")
    commands = {"scan": cmd_scan, "run": cmd_run, "sessions": cmd_sessions,
                "instances": cmd_instances, "config": cmd_config, "parse": cmd_parse,
                "tray": cmd_tray, "import": cmd_import, "install": cmd_install, "autostart": cmd_autostart,
                "probe": cmd_probe}
    return commands[args.cmd](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
