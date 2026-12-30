"""Dashboard : données (pur) et API Flask."""
import datetime as dt

import pytest

from mctracker import demo, paths
from mctracker.store import Store
from mctracker.web import app as web, data

from test_stats import add_session, ts

NOW = ts(9, 12)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    add_session(s, ts(8, 20), [
        ("MENU", None, 0, ts(8, 20), ts(8, 20, 10)),
        ("SOLO", "Life Word", 0, ts(8, 20, 10), ts(8, 21)),
        ("QUEUE", "2b2t.org", 0, ts(8, 21), ts(8, 21, 30)),
        ("MULTI", "2b2t.org", 0, ts(8, 21, 30), ts(8, 22)),
        ("MULTI", "2b2t.org", 1, ts(8, 22), ts(8, 23)),
        ("MENU", None, 0, ts(8, 23), ts(8, 23, 30)),
        ("MULTI", "2b2t.org", 0, ts(8, 23, 30), ts(9, 0, 30)),
    ])
    add_session(s, ts(5, 18), [("MULTI", "amis.aternos.me", None, ts(5, 18), ts(5, 19))],
                instance="Survie", launcher="curseforge")
    yield s
    s.close()


def test_build_totals_and_servers(store):
    d = data.build(store, now=NOW)
    t = d["totals"]
    assert t["play"] == (50 + 30 + 60 + 60) * 60
    assert t["afk"] == 3600 and t["queue"] == 1800 and t["unknown_afk"] == 3600
    assert t["connections"] == 3 and t["sessions"] == 2 and t["played_days"] == 3
    srv = {s["name"]: s for s in d["servers"]}
    assert srv["2b2t.org"]["connections"] == 2
    assert srv["2b2t.org"]["play"] == 90 * 60 and srv["2b2t.org"]["afk"] == 3600
    assert srv["2b2t.org"]["avg_queue"] == 900
    assert srv["2b2t.org"]["days"] == 2                          # passe minuit
    assert d["timeline"]["granularity"] == "day"
    assert d["by_world"][0]["name"] == "Life Word"
    assert d["sessions"][0]["places"] == ["Life Word", "2b2t.org"]
    # AFK : aucun (0) ≠ inconnu (NULL)
    by_inst = {s["instance"]: s for s in d["sessions"]}
    assert by_inst["Survie"]["afk"] == 0 and by_inst["Survie"]["unknown_afk"] == 3600
    assert by_inst["2b2t"]["afk"] == 3600 and by_inst["2b2t"]["unknown_afk"] == 0
    assert srv["amis.aternos.me"]["unknown_afk"] == 3600 and srv["2b2t.org"]["unknown_afk"] == 0


def test_server_colors_limited_and_stable(store):
    for i, name in enumerate(["a.net", "b.net", "c.net", "d.net"]):
        add_session(store, ts(7, 10 + i), [("MULTI", name, 0, ts(7, 10 + i), ts(7, 10 + i, 50 - 10 * i))])
    d = data.build(store, now=NOW)
    colors = {s["name"]: s["color"] for s in d["servers"]}
    assert sorted(c for c in colors.values() if c is not None) == [0, 1, 2]
    assert sum(c is None for c in colors.values()) == len(colors) - data.SERVER_COLORS
    names = [s["name"] for s in d["server_evolution"]["series"]]
    assert names[-1] == "Autres" and len(names) == data.SERVER_COLORS + 1
    # un serveur sans couleur, filtré seul, garde sa propre série (grise)
    lone = [n for n, c in colors.items() if c is None][0]
    ev = data.build(store, now=NOW, server=lone)["server_evolution"]["series"]
    assert [s["name"] for s in ev] == [lone] and ev[0]["color"] is None


def test_build_include_afk(store):
    d = data.build(store, now=NOW, include_afk=True)
    assert d["totals"]["play"] == (50 + 30 + 60 + 60 + 60) * 60
    tl = d["timeline"]
    assert sum(tl["afk"]) == 0 and sum(tl["multi"]) == (30 + 60 + 60 + 60) * 60
    d = data.build(store, now=NOW)
    assert sum(d["timeline"]["afk"]) == 3600


def test_build_server_filter_keeps_colors(store):
    full = data.build(store, now=NOW)
    only = data.build(store, now=NOW, server="aternos")
    color = {s["name"]: s["color"] for s in full["servers"]}
    assert [s["name"] for s in only["servers"]] == ["amis.aternos.me"]
    assert only["servers"][0]["color"] == color["amis.aternos.me"]
    assert only["totals"]["solo"] == 0


def test_hours_heatmap_splits_at_hours(store):
    d = data.build(store, now=NOW)
    sunday = d["hours"][6]                                       # 8/11/2026 = dimanche
    assert sunday[20] == 50 * 60                                 # solo 20h10-21h
    assert sunday[23] == 30 * 60
    assert d["hours"][0][0] == 30 * 60                           # lundi 0h-0h30


def test_granularity():
    d = dt.date(2026, 1, 1)
    assert data.granularity(d, d + dt.timedelta(days=30)) == "day"
    assert data.granularity(d, d + dt.timedelta(days=200)) == "week"
    assert data.granularity(d, d + dt.timedelta(days=800)) == "month"
    assert data.buckets(dt.date(2026, 11, 4), dt.date(2026, 11, 17), "week") == [
        dt.date(2026, 11, 2), dt.date(2026, 11, 9), dt.date(2026, 11, 16)]


def test_api_readonly_real_db(store, tmp_path):
    path = store.path
    store.close()
    before = path.read_bytes()
    client = web.create_app(db_path=path, clock=lambda: NOW).test_client()
    r = client.get("/api/dashboard?days=7&include_afk=1")
    assert r.status_code == 200
    j = r.get_json()
    assert j["demo"] is False and j["include_afk"] is True
    assert j["totals"]["afk"] == 3600
    assert client.get("/api/dashboard?server=2b2t").get_json()["filters"]["server"] == "2b2t"
    assert client.get("/api/dashboard?since=pas-une-date").status_code == 400
    assert path.read_bytes() == before
    ro = Store(path, readonly=True)
    with pytest.raises(Exception):
        ro.db.execute("DELETE FROM sessions")
    ro.close()


def test_api_pages(store):
    client = web.create_app(db_path=store.path, clock=lambda: NOW).test_client()
    page = client.get("/")
    assert page.status_code == 200 and b"chart.umd.min.js" in page.data
    assert client.get("/static/chart.umd.min.js").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_api_missing_db(tmp_path):
    client = web.create_app(db_path=tmp_path / "absente.sqlite3").test_client()
    r = client.get("/api/dashboard")
    assert r.status_code == 404 and "Pas encore de données" in r.get_json()["error"]
    assert not (tmp_path / "absente.sqlite3").exists()


def test_api_demo_never_opens_real_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    client = web.create_app(demo_store=demo.demo_store(NOW), clock=lambda: NOW).test_client()
    j = client.get("/api/dashboard?days=30").get_json()
    assert j["demo"] is True and j["totals"]["play"] > 0 and j["servers"]
    assert not paths.db_file().exists()
    with pytest.raises(ValueError):
        web.create_app(db_path=tmp_path / "x", demo_store=demo.demo_store(NOW))


def test_server_palette_pinned_then_auto():
    order = ["a.net", "b.net", "c.net", "d.net"]
    assert data.server_palette(order) == {"a.net": 0, "b.net": 1, "c.net": 2}
    # réglés d'abord, dans l'ordre, casse ignorée ; places restantes = top automatique
    assert data.server_palette(order, ["D.NET", "c.net"]) == {"d.net": 0, "c.net": 1, "a.net": 2}
    # au-delà de 3 : ignorés ; doublons ignorés
    assert data.server_palette(order, ["d.net", "d.net", "c.net", "b.net", "a.net"]) == {
        "d.net": 0, "c.net": 1, "b.net": 2}
    # serveur réglé pas encore joué : garde sa place
    assert data.server_palette(order, ["jamais.joue"]) == {"jamais.joue": 0, "a.net": 1, "b.net": 2}


def test_server_colors_from_config(store):
    add_session(store, ts(7, 10), [("MULTI", "mc.hypixel.net", 0, ts(7, 10), ts(7, 10, 5))])
    auto = {s["name"]: s["color"] for s in data.build(store, now=NOW)["servers"]}
    assert auto["mc.hypixel.net"] == 2                           # le moins joué
    client = web.create_app(db_path=store.path, clock=lambda: NOW,
                            server_colors=["mc.hypixel.net"]).test_client()
    j = client.get("/api/dashboard").get_json()
    colors = {s["name"]: s["color"] for s in j["servers"]}
    assert colors == {"mc.hypixel.net": 0, "2b2t.org": 1, "amis.aternos.me": 2}
