"""Mention Mojang (« NOT AN OFFICIAL MINECRAFT PRODUCT… ») : texte exact partout où elle doit apparaître."""
import re
from pathlib import Path

from mctracker import brand, i18n

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "src" / "mctracker" / "web" / "static"
NOTICE = "NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT."


def test_notice_is_exact_in_every_language():
    assert brand.LEGAL_NOTICE == NOTICE
    for lang in ("fr", "en"):
        assert i18n.catalog(lang)["ui.legal"] == NOTICE


def test_notice_in_window_footer_about_and_wizard():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<footer class="app-legal"[^>]*>' + re.escape(NOTICE) + "</footer>", html)
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.app-legal \{[^}]*position: fixed", css)              # permanent (hors défilement)
    js = (STATIC / "shell.js").read_text(encoding="utf-8")
    about = js[js.index("function renderAbout"):]
    about = about[:about.index("\n  }\n")]
    assert 'tr("ui.legal")' in about                                           # À propos
    assert js.count('tr("ui.legal")') >= 2                                      # + assistant


def test_notice_in_installer_and_exe_properties():
    iss = (ROOT / "packaging" / "grindmeter.iss").read_text(encoding="utf-8")
    assert f'#define LegalNotice "{NOTICE}"' in iss
    assert "AppCopyright={#LegalNotice}" in iss and "VersionInfoCopyright={#LegalNotice}" in iss
    for lang in ("fr", "en"):
        assert f'InfoBeforeFile: "legal-{lang}.txt"' in iss
        raw = (ROOT / "packaging" / f"legal-{lang}.txt").read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf") and NOTICE in raw.decode("utf-8-sig")
    spec = (ROOT / "packaging" / "grindmeter.spec").read_text(encoding="utf-8")
    assert 'version="version_info.txt"' in spec


def test_exe_version_file(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("gm_build", ROOT / "packaging" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path / "v.txt"
    mod.write_version_file(out)
    text = out.read_text(encoding="utf-8")
    assert f'StringStruct("LegalCopyright", {NOTICE!r})' in text
    assert """StringStruct("ProductName", 'Grindmeter')""" in text
    from mctracker import __version__
    nums = tuple(int(p) for p in (__version__.split(".") + ["0"] * 4)[:4])
    assert f"filevers={nums}" in text
