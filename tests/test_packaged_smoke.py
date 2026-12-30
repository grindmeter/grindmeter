"""Smoke test de l'exe construit (release/Grindmeter/Grindmeter.exe). Ignoré s'il n'existe pas.

Le lance UNIQUEMENT avec --version / --selftest : aucune fenêtre, aucune icône, aucune écriture dans
le registre ni dans les dossiers de données (MCTRACKER_HOME temporaire, vérifié vide ensuite).
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

EXE = Path(__file__).resolve().parent.parent / "release" / "Grindmeter" / "Grindmeter.exe"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not EXE.exists(),
                                reason="exe non construit (python packaging/build.py, sous Windows)")


def _run(flag, tmp_path):
    home, out = tmp_path / "home", tmp_path / "out.txt"
    env = {**os.environ, "MCTRACKER_HOME": str(home)}
    proc = subprocess.run([str(EXE), flag, "--out", str(out)], env=env, capture_output=True, timeout=120)
    return proc.returncode, out.read_text(encoding="utf-8") if out.exists() else "", home


def _run_value():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as h:
            return sorted(winreg.EnumValue(h, i) for i in range(winreg.QueryInfoKey(h)[1]))
    except OSError:
        return None


def test_dev_server_is_not_shipped():
    """Flask (mctime dashboard, dev) ne doit pas être dans l'exe ; les licences des bibliothèques, si."""
    root = EXE.parent
    names = {p.name.lower() for p in root.rglob("*")}
    assert not {n for n in names if n.startswith(("flask", "werkzeug", "jinja2"))}
    from PyInstaller.archive.readers import CArchiveReader
    modules = set(CArchiveReader(str(EXE)).open_embedded_archive("PYZ.pyz").toc)
    assert "mctracker.web.payload" in modules
    assert not {m for m in modules if m.split(".")[0] in ("flask", "werkzeug", "jinja2") or m == "mctracker.web.app"}
    notices = (root / "THIRD-PARTY-LICENSES.txt").read_text(encoding="utf-8").lower()
    for lib in ("pystray", "pywebview", "psutil", "pillow", "cryptography", "dnspython", "chart.js"):
        assert lib in notices, lib


def test_version(tmp_path):
    code, text, home = _run("--version", tmp_path)
    assert code == 0 and text.startswith("Grindmeter ")
    assert not home.exists()


def test_selftest_frozen_has_everything_and_touches_nothing(tmp_path):
    before = _run_value()                                   # lecture seule du registre
    code, text, home = _run("--selftest", tmp_path)
    assert code == 0, text
    assert text.startswith("OK ") and '"frozen": true' in text
    assert not home.exists()
    assert _run_value() == before
