"""`mctime` de bout en bout sur une base de test (MCTRACKER_HOME)."""
import datetime as dt

import pytest

from mctracker import cli, paths
from mctracker.store import Store

from test_stats import add_session, ts


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    store = Store(paths.db_file())
    add_session(store, ts(8, 20), [
        ("SOLO", "Life Word", 0, ts(8, 20), ts(8, 21)),
        ("QUEUE", "2b2t.org", 0, ts(8, 21), ts(8, 21, 5)),
        ("MULTI", "2b2t.org", 0, ts(8, 21, 5), ts(8, 22)),
        ("MULTI", "2b2t.org", 1, ts(8, 22), ts(8, 23)),
    ])
    add_session(store, ts(5, 18), [("MULTI", "amis.aternos.me", None, ts(5, 18), ts(5, 19))],
                instance="Survie", launcher="curseforge")
    store.close()
    return tmp_path


@pytest.fixture
def fixed_now(monkeypatch):
    now = ts(8, 23, 30)
    monkeypatch.setattr(cli.time, "time", lambda: now)
    return now


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, capsys.readouterr().out


def test_today_default_excludes_afk(home, fixed_now, capsys):
    code, out = run(capsys)
    assert code == 0
    assert "Aujourd'hui — dimanche 8 novembre" in out
    assert "Temps de jeu        1h55m   solo 1h00m · multi 0h55m" in out
    assert "AFK                 1h00m   non compté" in out
    assert "File d'attente      0h05m" in out
    assert "2b2t.org" in out and "Life Word" in out
    assert "aternos" not in out                      # autre jour


def test_include_afk_flag_anywhere(home, fixed_now, capsys):
    _, out1 = run(capsys, "--include-afk")
    _, out2 = run(capsys, "today", "--include-afk")
    for out in (out1, out2):
        assert "Temps de jeu        2h55m" in out
        assert "inclus dans le temps de jeu" in out


def test_include_afk_from_config(home, fixed_now, capsys):
    (home / "config.toml").write_text("[stats]\ninclude_afk = true\n", encoding="utf-8")
    _, out = run(capsys)
    assert "Temps de jeu        2h55m" in out
    _, out = run(capsys, "--no-include-afk")
    assert "Temps de jeu        1h55m" in out


def test_week(home, fixed_now, capsys):
    code, out = run(capsys, "week")
    assert code == 0
    assert "7 derniers jours" in out
    assert "jeu. 05/11" in out and "dim. 08/11" in out
    assert "amis.aternos.me" in out
    assert "Série : 1 jour(s) d'affilée (record : 1)" in out


def test_stats_server(home, fixed_now, capsys):
    code, out = run(capsys, "stats", "--server", "2b2t")
    assert code == 0
    assert "serveur 2b2t.org" in out
    assert "Connexions              1" in out
    assert "solo 0h00m · multi 0h55m" in out
    code, out = run(capsys, "stats", "--server", "hypixel")
    assert code == 1 and "Aucun serveur" in out


def test_stats_range(home, fixed_now, capsys):
    _, out = run(capsys, "stats", "--since", "2026-11-05", "--until", "05/11/2026")
    assert "Du 05/11/2026 au 05/11/2026" in out
    assert "multi 1h00m" in out                      # AFK inconnu = joué
    assert "sans info AFK" in out


def test_export_file(home, fixed_now, capsys, tmp_path):
    out_file = tmp_path / "export.csv"
    code, out = run(capsys, "export", "-o", str(out_file), "--server", "aternos")
    assert code == 0 and "1 ligne(s)" in out
    data = out_file.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")          # BOM pour Excel
    assert "amis.aternos.me" in data.decode("utf-8-sig")


def test_no_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path / "vide"))
    code, out = run(capsys, "week")
    assert code == 1 and "Pas encore de données" in out


def test_bars_ascii_fallback():
    import io

    class Ascii(io.StringIO):
        encoding = "ascii"
    bars = cli.Bars(Ascii(), width=10)
    assert bars(5, 10) == "#####     "
    assert cli.Bars(io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), width=4)(1, 1) == "████"
