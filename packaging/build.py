"""Construit release/Grindmeter/ (PyInstaller) puis release/Grindmeter-setup.exe (Inno Setup).

    .venv-win\\Scripts\\python packaging\\build.py [--no-installer] [--release]

N'exécute ni l'exe ni l'installeur. `release/` n'est pas versionné. L'icône `packaging/grindmeter.ico` vient du
kit de marque (grindmeter-brand, versionnée) : ne plus la redessiner ici.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
OUT = ROOT / "release"
PROJECT = "mctracker"
CHARTJS_LICENSE = """The MIT License (MIT)

Copyright (c) 2014-2024 Chart.js Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."""
ISCC_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
]


VERSION_TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable("040904B0", [
      StringStruct("CompanyName", {company!r}),
      StringStruct("FileDescription", {name!r}),
      StringStruct("FileVersion", {ver!r}),
      StringStruct("InternalName", {name!r}),
      StringStruct("LegalCopyright", {notice!r}),
      StringStruct("OriginalFilename", {exe!r}),
      StringStruct("ProductName", {name!r}),
      StringStruct("ProductVersion", {ver!r})])]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])])
  ]
)
"""


def write_version_file(dest: Path) -> None:
    """Propriétés de Grindmeter.exe (Explorateur > Propriétés > Détails) : nom, version, mention Mojang."""
    sys.path.insert(0, str(ROOT / "src"))
    from mctracker import brand
    ver = version()
    nums = tuple((int(p) if p.isdigit() else 0) for p in (ver.split(".") + ["0"] * 4)[:4])
    dest.write_text(VERSION_TEMPLATE.format(nums=nums, name=brand.APP_NAME,
                                            company=brand.PUBLISHER or brand.APP_NAME, ver=ver, notice=brand.LEGAL_NOTICE,
                                            exe=f"{brand.APP_NAME}.exe"), encoding="utf-8")


def version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from mctracker import __version__
    return __version__


def publisher() -> tuple[str, str]:
    sys.path.insert(0, str(ROOT / "src"))
    from mctracker import brand
    return brand.PUBLISHER, brand.CONTACT


def third_party_licenses(dest: Path) -> list[str]:
    """Licences des bibliothèques embarquées dans l'exe (obligation de presque toutes). Renvoie celles sans texte."""
    import re
    from importlib import metadata
    todo, seen, parts, missing = [PROJECT], set(), [], []
    while todo:
        name = re.sub(r"[-_.]+", "-", todo.pop()).lower()
        if name in seen:
            continue
        seen.add(name)
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue                                      # dépendance d'une autre plateforme
        for req in dist.requires or []:
            if "extra ==" not in req:
                todo.append(re.match(r"[A-Za-z0-9._-]+", req).group(0))
        if name == PROJECT:
            continue
        meta = dist.metadata
        texts = [f.locate().read_text(encoding="utf-8", errors="replace") for f in dist.files or []
                 if re.match(r"(licen[cs]e|copying|notice)", f.name, re.I) and f.locate().is_file()]
        label = meta.get("License-Expression") or (meta.get("License") or "").strip().split("\n")[0]
        if not texts:
            missing.append(name)
        parts.append((name, f"{meta['Name']} {dist.version} ({label or 'voir le texte'})\n"
                            f"{meta.get('Home-page') or ''}\n\n" + "\n\n".join(texts)))
    python = Path(sys.base_prefix) / "LICENSE.txt"
    parts.append(("python", f"Python {sys.version.split()[0]}\n\n"
                  + (python.read_text(encoding="utf-8", errors="replace") if python.exists() else "PSF-2.0")))
    parts.append(("chart.js", "Chart.js 4.4.7 (MIT)\nhttps://www.chartjs.org\n\n" + CHARTJS_LICENSE))
    sep = "\n\n" + "=" * 78 + "\n\n"
    dest.write_text("Third-party software included in Grindmeter\n" + sep
                    + sep.join(text.strip() for _, text in sorted(parts)) + "\n", encoding="utf-8")
    return missing


def main() -> int:
    who, contact = publisher()
    if not (who and contact):
        print("ATTENTION : éditeur ou contact absent (src/mctracker/brand.py), exigés par Mojang avant diffusion.",
              file=sys.stderr)
        if "--release" in sys.argv:
            return 3
    OUT.mkdir(exist_ok=True)
    write_version_file(PKG / "version_info.txt")
    shutil.rmtree(OUT / "Grindmeter", ignore_errors=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", str(OUT), "--workpath", str(OUT / "work"),
                    str(PKG / "grindmeter.spec")], check=True, cwd=PKG)
    exe = OUT / "Grindmeter" / "Grindmeter.exe"
    if not exe.exists():
        print("Grindmeter.exe absent après PyInstaller", file=sys.stderr)
        return 1
    missing = third_party_licenses(OUT / "Grindmeter" / "THIRD-PARTY-LICENSES.txt")
    if missing:
        print("Licence sans texte dans le paquet installé : " + ", ".join(missing), file=sys.stderr)
    if (ROOT / "LICENSE").exists():
        shutil.copy2(ROOT / "LICENSE", OUT / "Grindmeter" / "LICENSE.txt")
    if "--no-installer" in sys.argv:
        return 0
    iscc = next((p for p in ISCC_CANDIDATES if p.exists()), None)
    if iscc is None:
        print("Inno Setup (ISCC.exe) introuvable : installeur non construit", file=sys.stderr)
        return 2
    subprocess.run([str(iscc), f"/DAppVersion={version()}", f"/O{OUT}", f"/DSourceDir={OUT / 'Grindmeter'}",
                    f"/DPublisher={who or 'Grindmeter'}", f"/DContact={contact}",
                    str(PKG / "grindmeter.iss")], check=True)
    print(f"OK : {OUT / 'Grindmeter-setup.exe'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
