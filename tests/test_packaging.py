"""Code lié au packaging : WebView2, --version / --selftest, commande Run de l'exe gelé."""
import sys

from mctracker import autostart, cli_tracker, selftest, webview2


def test_webview2_detection_with_fake_registry():
    seen = []

    def reader(hive, key):
        seen.append(hive)
        return "120.0.1" if hive == "HKCU" else None

    assert webview2.installed(reader)
    assert webview2.version(reader) == "120.0.1"
    assert not webview2.installed(lambda h, k: None)
    assert not webview2.installed(lambda h, k: "0.0.0.0")      # valeur placeholder = absent


def test_version_flag_writes_out_file_and_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path / "home"))
    out = tmp_path / "v.txt"
    assert cli_tracker.main(["--version", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("Grindmeter ")
    assert not (tmp_path / "home").exists()                   # aucune écriture de données


def test_selftest_passes_from_sources(tmp_path, monkeypatch):
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path / "home"))
    out = tmp_path / "s.txt"
    assert cli_tracker.main(["--selftest", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("OK ")
    assert not (tmp_path / "home").exists()
    ok, info = selftest.run()
    assert ok and info["problems"] == []


def test_frozen_run_command_points_to_installed_exe(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Users\x\AppData\Local\Programs\Grindmeter\Grindmeter.exe")
    assert autostart.command() == f'"{sys.executable}" tray --at-login'
    assert autostart.launch_args() == [sys.executable, "tray"]
    assert autostart.default_registry.__name__            # le garde-fou « sources » ne s'applique pas gelé


def test_source_run_command_unchanged(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert "-m mctracker tray --at-login" in autostart.command()


def test_webview_profile_in_reserved_subfolder_not_temp(tmp_path, monkeypatch):
    """Profil WebView2 dans <données>/webview (pywebview le vide en entier à la fermeture : jamais le dossier
    des données lui-même), et supprimé par le désinstalleur."""
    from pathlib import Path
    from mctracker import paths, window
    monkeypatch.setenv("MCTRACKER_HOME", str(tmp_path))
    opts = window.start_options()
    assert opts["private_mode"] is True
    assert Path(opts["storage_path"]) == tmp_path / "webview" == paths.webview_dir()
    monkeypatch.setattr(paths, "webview_dir", paths.data_dir)
    import pytest
    with pytest.raises(RuntimeError):
        window.start_options()
    iss = (Path(__file__).resolve().parent.parent / "packaging" / "grindmeter.iss").read_text(encoding="utf-8")
    assert "DelTree(LocalDir + '\\webview', True, True, True);" in iss


def test_window_opens_page_as_file_url_so_no_local_http_server(monkeypatch):
    """Un chemin (pas une URL) ferait démarrer à pywebview un serveur HTTP sur 127.0.0.1 (constaté)."""
    import types
    from mctracker import window
    seen = {}

    class _Hook:
        def __iadd__(self, f):
            return self

    def create_window(title, **kw):
        seen.update(kw)
        return types.SimpleNamespace(events=types.SimpleNamespace(closing=_Hook()))

    fake = types.SimpleNamespace(create_window=create_window, FileDialog=None)
    monkeypatch.setitem(sys.modules, "webview", fake)
    window.AppWindow(types.SimpleNamespace())
    assert seen["url"].startswith("file:///") and seen["url"].endswith("/index.html")
    assert "http_server" not in seen
