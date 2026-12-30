"""`Grindmeter.exe --version` / `--selftest` : vérifie l'exe gelé sans fenêtre, sans icône, sans
registre et sans rien écrire dans les dossiers de données (utilisé par le smoke test)."""
from __future__ import annotations

import importlib
import json
import sys
from importlib import resources

from . import __version__, brand

MODULES = ["psutil", "dns.resolver", "PIL.Image", "cryptography.hazmat.primitives.asymmetric.ed25519",
           "mctracker.appcore", "mctracker.detect.scanner", "mctracker.store",
           "mctracker.importer", "mctracker.api", "mctracker.tray_icons"]
WIN_MODULES = ["webview", "pystray", "mctracker.tray"]    # pystray exige un affichage (absent sous Linux sans X)
RESOURCES = [("mctracker", "default_config.toml"), ("mctracker", "legacy_v01_defaults.toml"),
             ("mctracker", "locales/fr.json"), ("mctracker", "locales/en.json"),
             ("mctracker.web", "static/index.html"), ("mctracker.web", "static/app.js"),
             ("mctracker.web", "static/brand-mark.svg"), ("mctracker.web", "static/brand-logo-light.svg"),
             ("mctracker.web", "static/brand-logo-dark.svg")]
RESOURCES += [("mctracker", f"icons/grindmeter-{s}.ico") for s in ("idle", "playing", "afk", "paused", "error")]


def version_line() -> str:
    return f"{brand.APP_NAME} {__version__}"


def run() -> tuple[bool, dict]:
    problems: list[str] = []
    for name in MODULES + (WIN_MODULES if sys.platform == "win32" else []):
        try:
            importlib.import_module(name)
        except Exception as exc:                      # noqa: BLE001
            problems.append(f"import {name}: {exc}")
    for pkg, rel in RESOURCES:
        try:
            if not resources.files(pkg).joinpath(*rel.split("/")).is_file():
                problems.append(f"ressource absente: {pkg}/{rel}")
        except Exception as exc:                      # noqa: BLE001
            problems.append(f"ressource {pkg}/{rel}: {exc}")
    try:
        from . import i18n
        for lang in ("fr", "en"):
            if not i18n.catalog(lang).get("app.name") == brand.APP_NAME:
                problems.append(f"catalogue {lang}: app.name")
    except Exception as exc:                          # noqa: BLE001
        problems.append(f"i18n: {exc}")
    info = {"app": brand.APP_NAME, "version": __version__, "frozen": bool(getattr(sys, "frozen", False)),
            "python": sys.version.split()[0], "problems": problems}
    return not problems, info


def report(ok: bool, info: dict) -> str:
    return ("OK" if ok else "ECHEC") + " " + json.dumps(info, ensure_ascii=False)
