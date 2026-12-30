"""Alias de la config : renommer un serveur, fusionner des mondes solo (affichage seulement)."""
import tomllib

import pytest

from mctracker import cli, config, stats
from mctracker.store import Store
from mctracker.web import app as web, data

from test_stats import add_session, ts

def cfg_with(servers=None, worlds=None):
    cfg = tomllib.loads(config.default_config_text())
    cfg["aliases"] = {"servers": servers or {}, "worlds": worlds or {}}
    return cfg


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    add_session(s, ts(8, 10), [("SOLO", "Dragonstone", 0, ts(8, 10), ts(8, 11))])
    add_session(s, ts(8, 12), [("SOLO", "DragonStone", 0, ts(8, 12), ts(8, 13))])
    add_session(s, ts(8, 14), [("MULTI", "202.36.95.102", 0, ts(8, 14), ts(8, 15)),
                               ("MULTI", "2b2t.org", 0, ts(8, 15), ts(8, 16))])
    yield s
    s.close()


ALIASES = stats.aliases_from_cfg(cfg_with({"202.36.95.102": "Serveur de Max"},
                                          {"DRAGONSTONE": "Dragonstone"}))


def test_default_config_has_empty_alias_tables():
    a = stats.aliases_from_cfg(tomllib.loads(config.default_config_text()))
    assert a == stats.Aliases()


def test_load_applies_aliases_without_touching_db(store):
    sl = stats.load(store, aliases=ALIASES)
    assert set(stats.by_world(sl)) == {"Dragonstone"}
    assert stats.by_world(sl)["Dragonstone"].state("SOLO") == 7200
    assert set(stats.by_server(sl)) == {"Serveur de Max", "2b2t.org"}
    assert stats.visits(sl)["Serveur de Max"] == 1
    raw = {r[0] for r in store.db.execute("SELECT server FROM segments WHERE server IS NOT NULL")}
    assert "202.36.95.102" in raw                      # la base garde le nom d'origine
    assert set(stats.by_world(stats.load(store))) == {"Dragonstone", "DragonStone"}


def test_filter_uses_displayed_name(store):
    sl = stats.filter_slices(stats.load(store, aliases=ALIASES), server="max")
    assert {s.server for s in sl} == {"Serveur de Max"}


def test_bad_alias_values_are_ignored():
    a = stats.aliases_from_cfg(cfg_with({"a": 3, "b": "  ", "c": "C"}))
    assert a.servers == {"c": "C"}
    assert stats.aliases_from_cfg({"aliases": "x"}) == stats.Aliases()


def test_mctime_and_dashboard_show_aliases(store, capsys):
    rep = cli.Report(store, False, now=ts(9, 12), aliases=ALIASES)
    rep.range_stats(None, None, server=None, instance=None)
    out = capsys.readouterr().out
    assert "Serveur de Max" in out and "202.36.95.102" not in out and "DragonStone" not in out
    d = data.build(store, now=ts(9, 12), aliases=ALIASES, server_colors=["Serveur de Max"])
    names = {s["name"] for s in d["servers"]}
    assert "Serveur de Max" in names and "202.36.95.102" not in names


def test_dashboard_rereads_aliases_each_request(store, tmp_path):
    current = {"a": stats.Aliases()}
    app = web.create_app(db_path=tmp_path / "db.sqlite3", clock=lambda: ts(9, 12),
                         aliases=lambda: current["a"])
    client = app.test_client()
    names = lambda: {s["name"] for s in client.get("/api/dashboard").get_json()["servers"]}
    assert "202.36.95.102" in names()
    current["a"] = ALIASES
    assert "Serveur de Max" in names()


def test_unknown_afk_is_a_note_not_a_tile():
    from mctracker.web.app import STATIC
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'kpi("Sans info AFK"' not in js and 'S("unknown_note"' in js
