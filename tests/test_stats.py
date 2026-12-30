import csv
import datetime as dt
import io

import pytest

from mctracker import cli, stats
from mctracker.store import Store


def ts(d, h, m=0):
    return dt.datetime(2026, 11, d, h, m).timestamp()


def add_session(store, start, segments, instance="2b2t", launcher="officiel", end=None):
    """segments : [(état, serveur/monde, afk, début, fin)] ; le premier remplace le MENU initial."""
    sid = store.open_session(pid=1, proc_ctime=start, start=start, instance=instance, launcher=launcher,
                             game_dir=r"C:\g\x")
    first = True
    for state, name, afk, a, b in segments:
        server = name if state in ("MULTI", "QUEUE") else None
        world = name if state == "SOLO" else None
        if first and a == start:
            store.update_open_segment(sid, state, server, world, afk)
        else:
            store.new_segment(sid, a, state=state, server=server, world=world, afk=afk)
        first = False
    store.close_session(sid, end if end is not None else segments[-1][4])
    return sid


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    yield s
    s.close()


@pytest.fixture
def evening(store):
    """8/11 : 20h-20h10 menu, 20h10-21h solo, file 2b2t 21h-21h05, multi 21h05-23h dont AFK
    22h-23h ; 2e connexion 23h30 -> 9/11 00h30 (passe minuit)."""
    add_session(store, ts(8, 20), [
        ("MENU", None, 0, ts(8, 20), ts(8, 20, 10)),
        ("SOLO", "Life Word", 0, ts(8, 20, 10), ts(8, 21)),
        ("QUEUE", "2b2t.org", 0, ts(8, 21), ts(8, 21, 5)),
        ("MULTI", "2b2t.org", 0, ts(8, 21, 5), ts(8, 22)),
        ("MULTI", "2b2t.org", 1, ts(8, 22), ts(8, 23)),
        ("MENU", None, 0, ts(8, 23), ts(8, 23, 30)),
        ("MULTI", "2b2t.org", 0, ts(8, 23, 30), ts(9, 0, 30)),
    ])
    return store


def test_totals_and_afk_toggle(evening):
    t = stats.totals(stats.load(evening))
    assert t.state("SOLO") == 50 * 60
    assert t.afk == 3600
    assert t.play(include_afk=False) == (50 + 55 + 60) * 60
    assert t.play(include_afk=True) == (50 + 55 + 60 + 60) * 60
    assert t.queue == 5 * 60
    assert t.menu == 40 * 60
    assert t.total == 4.5 * 3600
    assert len(t.sessions) == 1


def test_midnight_split(evening):
    days = stats.per_day(stats.load(evening))
    d8, d9 = dt.date(2026, 11, 8), dt.date(2026, 11, 9)
    assert days[d8].state("MULTI") == (55 + 60 + 30) * 60
    assert days[d9].state("MULTI") == 30 * 60
    # bornes : load() rogne à l'intervalle demandé
    lo, hi = stats.local_midnight(d9), stats.local_midnight(d9 + dt.timedelta(days=1))
    assert stats.totals(stats.load(evening, lo, hi)).total == 30 * 60


def test_visits_ignore_afk_and_gap_splits(evening):
    # QUEUE -> MULTI -> MULTI(afk) = une connexion ; MENU puis MULTI = une 2e
    assert stats.visits(stats.load(evening)) == {"2b2t.org": 2}


def test_filters(evening, store):
    add_session(store, ts(10, 14), [("SOLO", None, None, ts(10, 14), ts(10, 15))], instance="Vanilla Plus",
                launcher="modrinth")
    sl = stats.load(store)
    srv = stats.filter_slices(sl, server="2B2T")
    assert {s.state for s in srv} == {"MULTI", "QUEUE"}
    assert stats.totals(stats.filter_slices(sl, instance="vanilla")).state("SOLO") == 3600
    assert stats.by_world(sl)["(monde inconnu)"].total == 3600
    assert stats.totals(sl).unknown_afk == 3600


def test_open_session_counts_until_heartbeat(store):
    sid = store.open_session(pid=1, proc_ctime=ts(8, 10), start=ts(8, 10), instance="x")
    store.heartbeat([sid], ts(8, 10, 20))
    assert stats.totals(stats.load(store)).total == 20 * 60


def test_streak():
    d = dt.date(2026, 11, 8)
    days = {d - dt.timedelta(days=i) for i in (1, 2, 3, 6, 7)}
    assert stats.streak(days, d) == (3, 3)          # pas encore joué aujourd'hui : série tient
    assert stats.streak(days | {d}, d) == (4, 4)
    assert stats.streak({d - dt.timedelta(days=5)}, d) == (0, 1)


def test_export_csv(evening):
    buf = io.StringIO()
    n = cli.export_csv(stats.load(evening), buf)
    rows = list(csv.DictReader(io.StringIO(buf.getvalue()), delimiter=";"))
    assert n == len(rows) == 8                       # 7 segments, le dernier coupé à minuit
    last = rows[-1]
    assert (last["date"], last["state"], last["server"], last["duration"]) == \
        ("2026-11-09", "MULTI", "2b2t.org", "0:30:00")
    assert rows[1]["world"] == "Life Word" and rows[4]["afk"] == "1"


def test_fmt():
    assert cli.fmt(0) == "0h00m"
    assert cli.fmt(3725) == "1h02m"
    assert cli.fmt(29) == "0h00m" and cli.fmt(31) == "0h01m"


def test_undetailed_time_counts_as_play_without_afk(store):
    """Instance inconnue (session live sans game_dir) : temps de processus = « non détaillé »,
    compté dans le temps de jeu hors AFK."""
    sid = store.open_session(pid=1, proc_ctime=ts(8, 8), start=ts(8, 8), instance="Instance inconnue")
    store.new_segment(sid, ts(8, 8, 30), state="MENU", afk=1)
    store.close_session(sid, ts(8, 9))
    t = stats.totals(stats.load(store))
    assert t.state(stats.OTHER, False) == 30 * 60 and t.menu == 0
    assert t.play(False) == 30 * 60 and t.play(True) == 60 * 60
