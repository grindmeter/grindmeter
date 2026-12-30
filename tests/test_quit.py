"""« Quitter » doit terminer le processus (18/11/2026 : l'icône disparaissait, mais python restait vivant avec
le verrou, donc tout relancement affichait « tourne déjà » sans icône). Cause : `AppWindow.quit` s'était retrouvée
imbriquée dans une fonction du module ; l'AttributeError levée dans le thread de pystray était avalée sans trace,
la fenêtre jamais détruite et `webview.start()` ne rendait jamais la main."""
import ast
import sys
import threading
import types
from pathlib import Path

import pytest

from mctracker import tray, window

SRC = Path(tray.__file__).parent


class FakeWindow:
    def __init__(self, destroyed: threading.Event):
        self.events = types.SimpleNamespace(closing=_Hooks())
        self._destroyed = destroyed
        self.calls: list[str] = []

    def destroy(self):
        self.calls.append("destroy")
        self._destroyed.set()

    def hide(self):
        self.calls.append("hide")

    def show(self):
        self.calls.append("show")

    def restore(self):
        pass

    def evaluate_js(self, js):
        pass


class _Hooks(list):
    def __iadd__(self, fn):
        self.append(fn)
        return self


def fake_webview(monkeypatch):
    """Module `webview` minimal : `start()` bloque jusqu'à `destroy()`, comme le vrai."""
    started, destroyed = threading.Event(), threading.Event()
    mod = types.SimpleNamespace(windows=[])

    def create_window(*a, **kw):
        w = FakeWindow(destroyed)
        mod.windows.append(w)
        return w

    def start(func=None, **kw):
        started.set()
        assert destroyed.wait(10), "webview.start ne rend jamais la main : fenêtre jamais détruite"

    mod.create_window, mod.start = create_window, start
    mod.FileDialog = types.SimpleNamespace(FOLDER=20, SAVE=30)
    mod.started = started
    monkeypatch.setitem(sys.modules, "webview", mod)
    return mod


def test_every_window_method_called_by_the_tray_exists():
    """Garde-fou structurel : toute méthode appelée sur `self.win` dans tray.py existe sur AppWindow."""
    tree = ast.parse((SRC / "tray.py").read_text(encoding="utf-8"))
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Attribute)
            and n.value.attr == "win" and isinstance(n.value.value, ast.Name) and n.value.value.id == "self"}
    assert {"run", "quit", "show"} <= used
    missing = sorted(a for a in used if not callable(getattr(window.AppWindow, a, None)))
    assert not missing, f"méthodes absentes d'AppWindow : {missing}"


def test_window_methods_are_not_nested_in_module_functions():
    """La cause exacte du bug : une méthode `def quit(self)` écrite après le `return` d'une fonction du module."""
    tree = ast.parse((SRC / "window.py").read_text(encoding="utf-8"))
    for fn in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        nested = [n.name for n in ast.walk(fn) if isinstance(n, ast.FunctionDef) and n is not fn
                  and n.args.args and n.args.args[0].arg == "self"]
        assert not nested, f"{fn.name} contient des méthodes égarées : {nested}"


def test_app_window_quit_makes_run_return(monkeypatch, tmp_path):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    wv = fake_webview(monkeypatch)
    win = window.AppWindow(types.SimpleNamespace())  # type: ignore[arg-type]
    assert win._on_closing() is False                   # fermer = cacher
    threading.Thread(target=lambda: (wv.started.wait(5), win.quit()), daemon=True).start()
    win.run()                                           # rend la main grâce à quit()
    assert wv.windows[0].calls == ["hide", "destroy"]
    assert win._on_closing() is True                    # après Quitter, la fermeture n'est plus annulée


class FakeIcon:
    def __init__(self, *a, **kw):
        self.stopped = threading.Event()
        self.title = ""

    def run_detached(self, setup=None):
        if setup:
            setup(self)

    def stop(self):
        self.stopped.set()

    def set_state(self, state):
        pass

    def update_menu(self):
        pass

    def notify(self, *a):
        pass


def _tray_app(monkeypatch, tmp_path):
    """TrayApp réelle, avec faux pywebview / pystray / icône, suivi et registre neutralisés."""
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    wv = fake_webview(monkeypatch)
    class Menu:
        SEPARATOR = None

        def __init__(self, *a, **kw):
            pass

    pystray = types.SimpleNamespace(MenuItem=lambda *a, **kw: None, Menu=Menu)
    monkeypatch.setitem(sys.modules, "pystray", pystray)
    monkeypatch.setattr(tray.tray_icons, "Icon", FakeIcon)
    monkeypatch.setattr(tray.tray_icons, "ensure_dpi_aware", lambda: None)
    monkeypatch.setattr(tray.webview2, "installed", lambda: True)
    from mctracker.settings import Settings
    app = tray.TrayApp(settings=Settings(tmp_path / "settings.json"))
    monkeypatch.setattr(app, "_sync_autostart", lambda: None)
    monkeypatch.setattr(app, "_hook_console_ctrl", lambda: None)
    stopped = []
    monkeypatch.setattr(app.core, "start", lambda: None)
    monkeypatch.setattr(app.core, "stop", lambda timeout=15.0: stopped.append(timeout))
    return app, wv, stopped


def test_quit_from_the_tray_ends_run_and_leaves_no_thread(monkeypatch, tmp_path):
    app, wv, stopped = _tray_app(monkeypatch, tmp_path)
    before = set(threading.enumerate())

    def click_quit():
        wv.started.wait(5)
        app._quit(app.icon)                             # comme le clic sur « Quitter » (thread de pystray)

    clicker = threading.Thread(target=click_quit, daemon=True)
    clicker.start()
    assert app.run() == 0
    clicker.join(5)
    assert stopped and app.icon.stopped.is_set() and app._quit_event.is_set()
    alive = [t for t in set(threading.enumerate()) - before if t.is_alive() and not t.daemon]
    assert not alive, f"threads qui empêcheraient le processus de finir : {alive}"


def test_quit_keeps_going_when_a_step_fails(monkeypatch, tmp_path, caplog):
    """Une étape en échec (suivi qui lève) n'empêche pas de détruire la fenêtre, et l'erreur est journalisée."""
    app, wv, _ = _tray_app(monkeypatch, tmp_path)

    def boom(timeout=15.0):
        raise RuntimeError("base verrouillée")

    monkeypatch.setattr(app.core, "stop", boom)
    threading.Thread(target=lambda: (wv.started.wait(5), app._quit(app.icon)), daemon=True).start()
    with caplog.at_level("ERROR", logger="mctracker.tray"):
        assert app.run() == 0
    assert "destroy" in wv.windows[0].calls
    assert any("suivi" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("stored", ["fr", "en"])
def test_main_sets_language_from_settings_before_any_dialog(stored, cfg, tmp_path, monkeypatch):
    """Le « tourne déjà » s'affichait dans la langue de repli (anglais) sur un Windows en français : main()
    règle la langue des réglages AVANT toute boîte de dialogue, sans rien écrire."""
    import json

    from mctracker import i18n, paths
    from mctracker.singleton import SingleInstance
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    paths.settings_file().write_text(json.dumps({"language": stored}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "pystray", types.ModuleType("pystray"))
    i18n.set_language("en" if stored == "fr" else "fr")          # l'inverse, pour voir le changement
    shown = []
    monkeypatch.setattr(tray, "message_box", lambda text, error=False: shown.append(text))
    with SingleInstance(paths.lock_file()):
        assert tray.main(cfg) == 2
    expected = i18n.catalog(stored)["tray.already_running"]
    assert shown == [expected]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json", "tracker.lock"]


def test_main_auto_language_follows_windows(cfg, tmp_path, monkeypatch):
    from mctracker import i18n, paths
    from mctracker.singleton import SingleInstance
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))                 # pas de settings.json : « auto »
    monkeypatch.setitem(sys.modules, "pystray", types.ModuleType("pystray"))
    monkeypatch.setattr(i18n, "system_language", lambda: "fr")
    i18n.set_language("en")
    shown = []
    monkeypatch.setattr(tray, "message_box", lambda text, error=False: shown.append(text))
    with SingleInstance(paths.lock_file()):
        assert tray.main(cfg) == 2
    assert "tourne déjà" in shown[0]
    assert not paths.settings_file().exists()                           # lecture seule : aucune migration écrite


def test_native_dialogs_and_notifications_are_translated():
    """Aucun texte en dur dans les boîtes de dialogue / notifications du tray : tout passe par t()."""
    tree = ast.parse((SRC / "tray.py").read_text(encoding="utf-8"))
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
        if name in ("message_box", "notify", "_notify", "MessageBoxW") and call.args:
            first = call.args[1] if name == "MessageBoxW" else call.args[0]
            assert not isinstance(first, (ast.Constant, ast.JoinedStr)), \
                f"texte en dur ligne {call.lineno} : {ast.unparse(first)}"
