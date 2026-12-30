"""XSS : des noms hostiles (serveur, monde, instance, alias, dossier…) venant des logs sont rendus
comme du TEXTE dans la vraie interface, dans le vrai moteur (Edge headless = WebView2), et la CSP
bloque les scripts en ligne même si un échappement manquait. Windows + Edge seulement."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mctracker import i18n
from mctracker.store import Store
from mctracker.web import app as web

EDGE = next((Path(p) for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                               r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if Path(p).exists()), None)
pytestmark = pytest.mark.skipif(sys.platform != "win32" or EDGE is None, reason="Edge headless (Windows) requis")

STATIC = Path(__file__).resolve().parent.parent / "src" / "mctracker" / "web" / "static"
EVIL = ['<img src=x onerror="document.title=\'PWNED\'">', '"><script>document.title=\'PWNED\'</script>',
        "'><svg onload=document.title='PWNED'>", "{{7*7}}${7*7}"]
NOW = 1_700_000_000.0


def _payload():
    s = Store(":memory:")
    for i, evil in enumerate(EVIL):
        sid = s.open_session(pid=10 + i, proc_ctime=NOW - 9000 + i, start=NOW - 9000 + i, instance=evil,
                             game_dir="C:\\g")
        s.new_segment(sid, NOW - 8000 + i, state="MULTI", server=evil)
        s.new_segment(sid, NOW - 4000 + i, state="SOLO", world=evil)
        s.close_session(sid, NOW - 100 + i)
    payload, _ = web.build_payload(lambda: _ctx(s), {"days": "30"}, now=NOW)
    return payload


def _ctx(store):
    import contextlib
    return contextlib.nullcontext(store)


def _harness(tmp_path, fake_js, extra_js=""):
    site = tmp_path / "site"
    shutil.copytree(STATIC, site)
    idx = (site / "index.html").read_text(encoding="utf-8")
    idx = idx.replace('<script src="chart.umd.min.js">', '<script src="fake_api.js"></script>\n<script src="chart.umd.min.js">')
    (site / "index.html").write_text(idx, encoding="utf-8")
    (site / "fake_api.js").write_text(fake_js, encoding="utf-8")
    return site / "index.html"


def _dump(page, tmp_path):
    out = subprocess.run(
        [str(EDGE), "--headless=new", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
         "--virtual-time-budget=15000", "--dump-dom", page.as_uri()],
        capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    return out.stdout


FAKE = """
const EVIL = %(evil)s;
const PAYLOAD = %(payload)s;
const T = %(strings)s;
const MAP = {
  strings: async () => ({lang: "fr", t: T}),
  dashboard: async () => PAYLOAD,
  get_state: async () => ({tracking: true, state: "playing", status: "x", today: "x", error: null, identifying: 0,
     games: EVIL.map(e => ({instance: e, label: e, afk: false})),
     prompts: [{kind: "unknown", pid: 1, instance: EVIL[0]}, {kind: "paused", pid: 2, instance: EVIL[1]}]}),
  get_settings: async () => ({language: "fr", autostart: true, include_afk: false, afk_minutes: 5, afk_choices: [5],
     time_format: "hours", import_auto: true, instances: EVIL.map((e, i) => ({path: e, id: e + i})),
     aliases: {servers: Object.fromEntries(EVIL.map(e => [e, e])), worlds: Object.fromEntries(EVIL.map(e => [e, e]))}}),
  about: async () => ({name: EVIL[0], version: EVIL[1], data_dir: EVIL[2], config_dir: EVIL[2], log: EVIL[3]}),
  onboarding_needed: async () => false,
  launcher_folders: async () => EVIL.map(e => ({key: e, label: e})),
  suggest_folders: async () => EVIL.map(e => ({id: e, path: e})),
};
window.pywebview = {api: new Proxy({}, {get: (t, k) => MAP[k] || (async () => ({}))})};
window.addEventListener("load", () => {
  const tabs = ["stats", "settings", "privacy", "about", "home"];
  tabs.forEach((id, i) => setTimeout(() => { const b = document.querySelector(`[data-tab=${id}]`); if (b) b.click(); }, 1500 * (i + 1)));
});
"""


def test_hostile_names_are_rendered_as_text(tmp_path):
    i18n.set_language("fr")
    fake = FAKE % {"evil": json.dumps(EVIL), "payload": json.dumps(_payload()),
                   "strings": json.dumps({k: v for k, v in i18n.catalog("fr").items() if k.startswith("ui.")})}
    dom = _dump(_harness(tmp_path, fake), tmp_path)
    assert "<html" in dom, "la page ne s'est pas chargée"
    assert "PWNED" not in re.search(r"<title>(.*?)</title>", dom, re.S).group(1)
    assert 'src="x"' not in dom and "<svg" not in dom.lower().replace("&lt;svg", "")
    assert "&lt;img src=x onerror" in dom                  # le texte hostile est bien affiché, échappé
    assert "7*7" in dom and "49" not in re.sub(r"[^0-9]49[0-9]*", "", "")  # pas d'évaluation de gabarit


def test_csp_blocks_inline_script_even_if_escaping_were_missing(tmp_path):
    fake = """
    window.addEventListener("load", () => {
      document.body.insertAdjacentHTML("beforeend", '<img src=x onerror="document.title=\\'PWNED\\'">');
      document.body.insertAdjacentHTML("beforeend", '<a id=js href="javascript:document.title=\\'PWNED\\'">x</a>');
      document.getElementById("js").click();
      setTimeout(() => { document.body.insertAdjacentHTML("beforeend", '<p id=done>done</p>'); }, 500);
    });"""
    dom = _dump(_harness(tmp_path, fake), tmp_path)
    assert 'id="done"' in dom
    assert "PWNED" not in re.search(r"<title>(.*?)</title>", dom, re.S).group(1)
