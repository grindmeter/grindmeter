"""Page Stats traduite (statsi18n.js, exécuté avec node) : FR et EN complets, plus de français en dur."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parent.parent / "src/mctracker/web/static"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")


def js(expr: str):
    src = json.dumps(str(STATIC / "statsi18n.js"))
    out = subprocess.run(["node", "-e", f"const I=require({src});console.log(JSON.stringify({expr}))"],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return json.loads(out)


def params(text):
    return set(re.findall(r"{(\w+)}", text))


def test_same_keys_and_params_in_both_languages():
    texts = js("I.TEXTS")
    assert set(texts["fr"]) == set(texts["en"])
    for key, fr in texts["fr"].items():
        assert params(fr) == params(texts["en"][key]), key


def test_every_key_used_by_the_page_exists():
    keys = set(js("I.TEXTS.fr"))
    app, html = ((STATIC / n).read_text(encoding="utf-8") for n in ("app.js", "index.html"))
    used = set(re.findall(r'\bS\("(\w+)"', app)) | set(re.findall(r'data-i18n(?:-aria)?="(\w+)"', html))
    for args in re.findall(r"\bS\([^()\"]*\? \"(\w+)\" : \"(\w+)\"", app):
        used |= set(args)
    used |= {"by_day", "by_week", "by_month", "MENU", "SOLO", "MULTI", "QUEUE", "no_data", "bad_filter"}
    assert len(used) > 80
    assert not used - keys


def test_no_french_left_in_the_script():
    code = re.sub(r"/\*.*?\*/", "", (STATIC / "app.js").read_text(encoding="utf-8"), flags=re.S)
    code = "\n".join(re.sub(r"(^|\s)//.*", "", line) for line in code.splitlines())
    assert not re.findall(r"[éèêàùôç]", code)


def test_values_are_inserted_once():
    assert js('I.text("fr", "live", {instance: "{where}", where: "x"})') == "En cours : {where} — x"
    assert js('I.text("de", "days_played")') == "Jours joués" and js('I.text("en-US", "never")') == "never"
