"""Interrupteur « Compter l'AFK » de Stats (app.js exécuté avec node, DOM et API Python simulés) :
il montre toujours l'état réellement appliqué aux chiffres — le défaut des Réglages au chargement,
puis le choix fait dans Stats — même si les réponses arrivent dans le désordre."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).parent.parent / "src/mctracker/web/static/app.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")

# Monte app.js dans un contexte vm : chaque appel à api.dashboard reste en attente jusqu'à
# h.respond(i), qui répond comme WindowApi.dashboard (paramètre de la requête, sinon défaut des Réglages).
HARNESS = r"""
const vm = require("vm"), fs = require("fs");
const els = {};
const el = (id) => els[id] ??= { id, checked: false, hidden: false, value: "", textContent: "", innerHTML: "",
  dataset: {}, style: {}, listeners: {}, addEventListener(t, f) { this.listeners[t] = f; },
  querySelectorAll: () => [], setAttribute() {} };
const pending = [], rendered = [];
let defaultAfk = false;
const api = { dashboard(q) { return new Promise((resolve) => pending.push({ q, resolve })); } };
const ctx = {
  document: { getElementById: el, documentElement: { lang: "fr" }, querySelectorAll: () => [], body: {}, hidden: false, addEventListener() {} },
  getComputedStyle: () => ({ getPropertyValue: () => "", fontFamily: "sans" }),
  matchMedia: () => ({ addEventListener() {} }), setInterval() {}, setTimeout,
  location: { search: "" }, history: { replaceState() {} }, URLSearchParams, Promise, console,
  Chart: { defaults: { font: {} } }, TimeFmt: { fmt: () => "" },
};
ctx.window = ctx;
ctx.pywebview = { api };
vm.createContext(ctx);
for (const f of [process.argv[1].replace(/app\.js$/, "statsi18n.js"), process.argv[1]]) vm.runInContext(fs.readFileSync(f, "utf8"), ctx);
ctx.render = (d) => rendered.push(!!d.include_afk);       // le rendu réel lit d.include_afk
const tick = () => new Promise((r) => setImmediate(r));
const h = {
  async respond(i) {
    const { q, resolve } = pending[i];
    resolve({ include_afk: "include_afk" in q ? q.include_afk === "1" : defaultAfk, time_format: "hours" });
    await tick(); await tick();
  },
  toggle(v) { el("include-afk").checked = v; el("include-afk").listeners.change({ target: el("include-afk") }); },
  setDefault(v) { defaultAfk = v; },
  settingsChanged(v) { defaultAfk = v; ctx.statsDefaultsChanged = true; ctx.reloadStats(); },
  get checkbox() { return el("include-afk").checked; },
  get applied() { return rendered.at(-1); },
  get state() { return vm.runInContext("state.include_afk", ctx); },
};
(async () => { const out = []; SCENARIO; console.log(JSON.stringify(out)); })();
"""


def run(scenario: str, default_afk: bool):
    script = HARNESS.replace("let defaultAfk = false;", f"let defaultAfk = {str(default_afk).lower()};")
    script = script.replace("SCENARIO", scenario)
    res = subprocess.run(["node", "-e", script, str(APP)], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


SNAP = "out.push([h.checkbox, h.applied, h.state]);"


@pytest.mark.parametrize("default", [True, False])
def test_first_load_shows_settings_default(default):
    # bug constaté : Réglages « Compter l'AFK » = On, Stats affichait « AFK compté » avec l'interrupteur sur Off
    assert run(f"await h.respond(0); {SNAP}", default) == [[default, default, default]]


@pytest.mark.parametrize("default", [True, False])
def test_toggle_in_stats_then_back(default):
    out = run(f"""await h.respond(0);
        h.toggle({str(not default).lower()}); await h.respond(1); {SNAP}
        h.toggle({str(default).lower()}); await h.respond(2); {SNAP}""", default)
    assert out == [[not default] * 3, [default] * 3]


def test_stale_response_does_not_override_click():
    # 1er chargement lent (défaut On) ; l'utilisateur coupe l'AFK avant la réponse ; l'ancienne réponse arrive en dernier
    out = run(f"h.toggle(false); await h.respond(1); await h.respond(0); {SNAP}", True)
    assert out == [[False, False, False]]


def test_settings_change_resyncs_toggle():
    # changé dans Stats (On), puis Réglages passe le défaut à Off : Stats repart du réglage
    out = run(f"""await h.respond(0); h.toggle(true); await h.respond(1);
        h.settingsChanged(false); await h.respond(2); {SNAP}""", False)
    assert out == [[False, False, False]]
