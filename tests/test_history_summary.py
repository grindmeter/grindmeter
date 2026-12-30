"""`stats.history_summary` (agrégats SQL, utilisé pour les périodes bornées) == calcul sur les tranches."""
import itertools
import random
import time

import pytest

from mctracker import demo, stats
from mctracker.store import Store
from mctracker.web import data

NOW = 1_760_000_000.0


def reference(store, now, aliases, ia, instance, server):
    history = stats.load(store, None, now, aliases)
    srv, inst = stats.by_server(history), stats.by_instance(history)
    return dict(
        server_order=sorted(srv, key=lambda k: (-srv[k].total, k)),
        instance_order=sorted(inst, key=lambda k: (-inst[k].total, k)),
        launchers={s.instance: s.launcher for s in history},
        first=min((s.start for s in history), default=None),
        played_days=stats.played_days(stats.filter_slices(history, instance=instance, server=server), ia))


def check(store, now, aliases):
    for ia, instance, server in itertools.product((False, True), (None, "sur", "2B2T", "zzz"),
                                                  (None, "2b2t", "hyp", "Chez", "zzz")):
        got = stats.history_summary(store, now, aliases, include_afk=ia, instance=instance, server=server)
        ref = reference(store, now, aliases, ia, instance, server)
        assert got.server_order == ref["server_order"], (ia, instance, server)
        assert got.instance_order == ref["instance_order"]
        assert got.launchers == ref["launchers"]
        assert got.first == ref["first"]
        assert got.played_days == ref["played_days"], (ia, instance, server)


def test_summary_matches_slices_on_demo_data():
    store = demo.demo_store(time.time())
    check(store, time.time(), None)


def test_summary_matches_with_aliases_and_open_session():
    now = time.time()
    store = demo.demo_store(now)
    store.open_session(pid=1, proc_ctime=now - 5000, start=now - 5000, instance="Vanilla Plus")   # session ouverte, sans dossier
    aliases = stats.Aliases(servers={"2b2t.org": "Anarchie"}, worlds={})
    check(store, now, aliases)


def test_ranged_dashboard_equals_full_path(tmp_path):
    """Le payload d'une période bornée est identique avec ou sans le résumé SQL."""
    now = time.time()
    store = demo.demo_store(now)
    for days in (7, 30, 200):
        since = stats.local_midnight(stats.day_of(now) - __import__("datetime").timedelta(days=days - 1))
        fast = data.build(store, since=since, now=now)
        # chemin de référence : forcer le calcul par tranches
        orig = stats.history_summary
        try:
            stats.history_summary = lambda st, until, aliases=None, **kw: _slow(st, until, aliases, **kw)
            slow = data.build(store, since=since, now=now)
        finally:
            stats.history_summary = orig
        assert fast == slow


def _slow(store, until, aliases, *, include_afk, instance, server):
    ref = reference(store, until, aliases, include_afk, instance, server)
    return stats.HistorySummary(**ref)


def test_summary_matches_on_random_data_with_midnights_and_long_segments():
    r = random.Random(3)
    store = Store(":memory:")
    now = NOW
    for i in range(300):
        start = now - r.uniform(0, 2 * 365 * 86400)
        dur = r.choice([r.uniform(60, 7200), r.uniform(7200, 40 * 3600)])        # certaines > 24 h
        sid = store.db.execute(
            'INSERT INTO sessions (pid, proc_ctime, start, "end", heartbeat, instance, game_dir, launcher, source) '
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (i, start, start, None if i == 299 else start + dur, start + dur, r.choice(["Survie", "2b2t", "Vanilla"]),
             None if i % 5 == 0 else "C:\\g", r.choice(["modrinth", None]), r.choice(["live", "import"]))).lastrowid
        t = start
        while t < start + dur:
            span = min(start + dur - t, r.uniform(30, 50000))
            state = r.choice(["MENU", "SOLO", "MULTI", "QUEUE"])
            store.db.execute('INSERT INTO segments (session_id,state,server,world,afk,start,"end") VALUES (?,?,?,?,?,?,?)',
                             (sid, state, r.choice(["2b2t.org", "Hypixel", "Chez Moi", None]) if state in ("MULTI", "QUEUE") else None,
                              "W" if state == "SOLO" else None, r.choice([0, 1, None]), t, None if (i == 299 and t + span >= start + dur) else t + span))
            t += span
    check(store, now, stats.Aliases(servers={"hypixel": "Hyp"}, worlds={}))


def test_import_coverage_index_equals_brute_force():
    from mctracker.discovery import norm
    from mctracker.importer import _Coverage
    r = random.Random(11)
    dirs = [r"C:\a\b", "c:/a/b/", r"D:\x"]
    ranges = []
    for _ in range(400):
        a = r.uniform(0, 100_000)
        ranges.append((r.choice(dirs + [None]), a, a + r.uniform(1, 5000), 0))
    cov = _Coverage(ranges)
    for _ in range(2000):
        key = norm(r.choice(dirs))
        lo = r.uniform(-1000, 105_000)
        hi = lo + r.uniform(0, 3000)
        want = any(g and norm(g) == key and a < hi and b > lo for g, a, b, _ in ranges)
        assert cov.hit(key, lo, hi) == want
    cov.add(norm(dirs[2]), 500_000, 500_100)
    assert cov.hit(norm(dirs[2]), 500_050, 500_060) and not cov.hit(norm(dirs[0]), 500_050, 500_060)
