"""Formats de durée du dashboard (timefmt.js, exécuté avec node) + réglage « Format du temps »."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from mctracker import settings as settings_mod

JS = Path(__file__).parent.parent / "src/mctracker/web/static/timefmt.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")

H, D = 3600, 86400


def js(expr: str):
    out = subprocess.run(["node", "-e", f"const T=require({json.dumps(str(JS))});console.log(JSON.stringify({expr}))"],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return json.loads(out)


@pytest.mark.parametrize("sec,hours,days", [
    (0, "0 min", "0 min"),
    (42 * 60, "42 min", "42 min"),
    (319 * H + 5 * 60, "319 h 05", "13 j 7 h 5 min"),
    (59.5 * 60, "1 h 00", "1 h 0 min"),                          # 59,5 min arrondi à 60 min
    (D, "24 h 00", "1 j 0 h 0 min"),
])
def test_main_formats(sec, hours, days):
    assert js(f"T.fmtHours({sec})") == hours
    assert js(f"T.fmtDays({sec},'fr')") == days


def test_equivalent_days_and_hours():
    eq = lambda sec, mode="hours", lang="fr": js(f"T.equivalent({sec},'{mode}','{lang}')")  # noqa: E731
    assert eq(23 * H) is None                                  # moins d'un jour : rien à ajouter
    assert eq(319 * H + 5 * 60) == "soit 13 j 7 h"             # arrondi à l'heure
    assert eq(319 * H + 40 * 60) == "soit 13 j 8 h"
    assert eq(48 * H) == "soit 2 j"                            # pas de « 0 h »
    assert eq(23 * H + 40 * 60) == "soit 1 j"                  # 23 h 40 → 24 h : retenue sur le jour
    assert eq(319 * H, lang="en") == "i.e. 13 d 7 h"


def test_equivalent_months():
    eq = lambda sec, mode="hours", lang="fr": js(f"T.equivalent({sec},'{mode}','{lang}')")  # noqa: E731
    assert eq(720 * H) == "soit 30 j"                          # 30 jours pile : pas encore des mois
    assert eq(721 * H) == "soit ≈ 1 mois"                      # au-delà de 30 j : mois, arrondi au jour
    assert eq(740 * H) == "soit ≈ 1 mois 1 j"
    assert eq(34 * D) == "soit ≈ 1 mois 4 j"
    assert eq(60 * D) == "soit ≈ 2 mois"
    assert eq(34 * D, lang="en") == "i.e. ≈ 1 mo 4 d"
    assert eq(34 * D, mode="days") == "soit ≈ 1 mois 4 j"      # en mode jours, seuls les mois s'ajoutent
    assert eq(10 * D, mode="days") is None


def test_time_format_setting(tmp_path):
    st = settings_mod.Settings(tmp_path / "settings.json")
    assert st.get("time_format") == "hours"
    st.update(time_format="days")
    assert settings_mod.Settings(tmp_path / "settings.json").get("time_format") == "days"
    with pytest.raises(ValueError):
        st.update(time_format="weeks")
