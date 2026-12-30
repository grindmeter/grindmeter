"""Mesures de performance sur une grosse base (10 ans, ~50 000 sessions).

    python tools/perf.py gen   <dossier>            # crée <dossier>/mctracker.sqlite3 (jamais la vraie base)
    python tools/perf.py stats <dossier>            # temps de l'onglet Stats (payload du dashboard)
    python tools/perf.py import <dossier> [N]       # temps du plan d'import (N fichiers de logs fabriqués)
    python tools/perf.py mem   <dossier>            # mémoire : AppCore (suivi) sur cette base + une Stats

Refuse de toucher quoi que ce soit hors du dossier donné.
"""
from __future__ import annotations

import gzip
import os
import random
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

DB = "mctracker.sqlite3"
SERVERS = ["2b2t.org", "hypixel.net", "mc.example.fr", "play.elarys.fr", "survie.perso.me", "pvp.arena.gg"] + \
          [f"srv{i}.example.org" for i in range(24)]
WORLDS = ["Survie", "Creatif", "Test", "Redstone"] + [f"Monde {i}" for i in range(16)]
INSTANCES = ["Vanilla Plus", "2b2t", "fabric-loader-1.21.10", "Survie", "Fabulously Optimized", "Lunar Client"]


def check(folder: Path) -> Path:
    folder = folder.resolve()
    if "mc-tracker" in folder.parts[-1].lower() and "test" not in folder.name.lower() and "perf" not in folder.name.lower():
        sys.exit("dossier suspect (ressemble au dossier réel) : utiliser un dossier dédié (ex. …\\perf-data)")
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["MCTRACKER_HOME"] = str(folder)
    os.environ["MCTRACKER_LEGACY_HOME"] = str(folder / "v01")
    for var in ("APPDATA", "LOCALAPPDATA"):
        (folder / var).mkdir(exist_ok=True)
        os.environ[var] = str(folder / var)
    os.environ["USERPROFILE"] = os.environ["HOME"] = str(folder)
    return folder


def gen(folder: Path, sessions: int = 50_000, years: int = 10) -> None:
    from mctracker.store import Store
    db = folder / DB
    db.unlink(missing_ok=True)
    Store(db).close()
    r = random.Random(7)
    now = time.time()
    t0 = now - years * 365 * 86400
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    seg_rows, n_seg = [], 0
    with con:
        for i in range(sessions):
            start = t0 + (now - t0) * i / sessions + r.uniform(0, 3600)
            inst = r.choice(INSTANCES)
            dur = r.uniform(600, 4 * 3600)
            cur = con.execute(
                'INSERT INTO sessions (pid, proc_ctime, start, "end", heartbeat, instance, game_dir, launcher, '
                "mc_version, loader, loader_version, source, import_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (1000 + i, start, start, start + dur, start + dur, inst, f"C:\\g\\{inst}", "modrinth", "1.21.10",
                 "fabric", "0.18.4", "import" if i % 3 == 0 else "live", f"k{i}" if i % 3 == 0 else None))
            sid, t = cur.lastrowid, start
            while t < start + dur - 1:
                span = min(start + dur - t, r.uniform(300, 3600))
                state = r.choices(["MENU", "SOLO", "MULTI", "QUEUE"], [1, 3, 5, 1])[0]
                server = r.choice(SERVERS) if state in ("MULTI", "QUEUE") else None
                world = r.choice(WORLDS) if state == "SOLO" else None
                seg_rows.append((sid, state, server, world, r.choice([0, 0, 0, 1, None]), t, t + span))
                t += span
            if len(seg_rows) > 20_000:
                con.executemany('INSERT INTO segments (session_id,state,server,world,afk,start,"end") '
                                "VALUES (?,?,?,?,?,?,?)", seg_rows)
                n_seg += len(seg_rows)
                seg_rows = []
        con.executemany('INSERT INTO segments (session_id,state,server,world,afk,start,"end") '
                        "VALUES (?,?,?,?,?,?,?)", seg_rows)
        n_seg += len(seg_rows)
    con.close()
    print(f"{sessions} sessions, {n_seg} segments, {db.stat().st_size / 1e6:.1f} Mo")


def timed(label, fn, repeat=3):
    best = None
    for _ in range(repeat):
        t = time.perf_counter()
        res = fn()
        d = time.perf_counter() - t
        best = d if best is None else min(best, d)
    print(f"{label:<45} {best * 1000:9.0f} ms")
    return res


def rss_mb() -> float:
    import psutil
    return psutil.Process().memory_info().rss / 1e6


def stats(folder: Path) -> None:
    from mctracker.store import Store
    from mctracker.web import payload as web
    Store(folder / DB).close()          # comme le tray au démarrage : crée les index manquants
    now = time.time()
    for label, args in (("Stats : 30 jours", {"days": "30"}), ("Stats : 365 jours", {"days": "365"}),
                        ("Stats : tout l'historique (10 ans)", {}),
                        ("Stats : tout, filtre serveur", {"server": "2b2t"}),
                        ("Stats : tout, filtre instance", {"instance": "Survie"})):
        timed(label, lambda a=args: web.build_payload(lambda: web.readonly_store(folder / DB), a, now=now,
                                                      include_afk=False))


def make_logs(folder: Path, n: int) -> Path:
    game = folder / "inst"
    logs = game / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (game / "mods").mkdir(exist_ok=True)
    if len(list(logs.glob("*.gz"))) >= n:
        return game
    base = time.time() - 3650 * 86400
    body = ("[12:00:00] [main/INFO]: Loading Minecraft 1.21.10 with Fabric Loader 0.18.4\n"
            "[12:00:20] [Render thread/INFO]: Connecting to 2b2t.org, 25565\n"
            "[12:00:25] [Render thread/INFO]: Loaded 628 advancements\n"
            + "[12:30:00] [Render thread/INFO]: [CHAT] hello\n" * 200
            + "[13:10:00] [Render thread/INFO]: Stopping!\n").encode()
    for i in range(n):
        day = time.gmtime(base + i * 1.7 * 86400)
        p = logs / f"{day.tm_year}-{day.tm_mon:02d}-{day.tm_mday:02d}-{i % 9 + 1}.log.gz"
        if not p.exists():
            p.write_bytes(gzip.compress(body))
            os.utime(p, (base + i * 1.7 * 86400,) * 2)
    return game


def do_import(folder: Path, n: int) -> None:
    from mctracker import config
    from mctracker.importer import Importer
    from mctracker.store import Store
    game = make_logs(folder, n)
    cfg = config.load()
    cfg["instances"] = [{"path": str(game), "name": "Perf"}]
    cfg["discovery"] = {"auto": False, "globs": []}
    store = Store(folder / DB)
    imp = Importer(cfg)
    plan = timed(f"Import : plan ({n} fichiers, 50 000 sessions)", lambda: imp.plan(store), repeat=1)
    print(f"  -> {len(plan.files)} fichiers, {len(plan.sessions)} sessions à ajouter")
    t = time.perf_counter()
    added = imp.apply(store, plan)
    print(f"{'Import : écriture (apply)':<45} {(time.perf_counter() - t) * 1000:9.0f} ms  ({added} sessions)")
    plan2 = timed("Import : plan suivant (tout déjà connu)", lambda: imp.plan(store), repeat=1)
    print(f"  -> {len(plan2.files)} fichiers, {len(plan2.sessions)} sessions à ajouter")
    store.close()


def mem(folder: Path) -> None:
    import threading
    from mctracker import config, paths
    from mctracker.appcore import AppCore
    from mctracker.settings import Settings
    from mctracker.store import Store
    from mctracker.web import payload as web

    print(f"départ                                         {rss_mb():9.0f} Mo")

    class NoScan:
        identifying = 0

        def scan(self):
            return []
    cfg = config.load(settings=Settings(folder / "settings.json"))
    cfg["tracker"]["poll_interval"] = 0.2
    cfg["import"]["auto"] = False
    core = AppCore(Settings(folder / "settings.json"), cfg=cfg, scanner_factory=lambda c: NoScan(),
                   store_factory=lambda: Store(paths.db_file()), legacy_check=lambda: False)
    core.start()
    time.sleep(5)
    print(f"tray (AppCore + suivi) sur la grosse base       {rss_mb():9.0f} Mo   (snapshot: {core.snap.state})")
    web.build_payload(lambda: web.readonly_store(paths.db_file()), {}, now=time.time(), include_afk=False)
    print(f"après une Stats « tout l'historique »            {rss_mb():9.0f} Mo")
    for _ in range(3):
        web.build_payload(lambda: web.readonly_store(paths.db_file()), {}, now=time.time(), include_afk=False)
    print(f"après 4 Stats d'affilée (fuite ?)                {rss_mb():9.0f} Mo")
    core.stop()


if __name__ == "__main__":
    cmd, folder = sys.argv[1], check(Path(sys.argv[2]))
    {"gen": lambda: gen(folder), "stats": lambda: stats(folder),
     "import": lambda: do_import(folder, int(sys.argv[3]) if len(sys.argv) > 3 else 2000),
     "mem": lambda: mem(folder)}[cmd]()
