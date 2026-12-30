"""Copie publiable du dépôt : `python tools/public_snapshot.py <dossier vide> [--check]`.

L'historique git contient une adresse e-mail personnelle et des notes internes : on publie donc un instantané du
dernier commit (`git archive`, notes internes exclues par .gitattributes), jamais le dépôt lui-même. Ne pousse rien.
`--check` : contrôle seulement (éditeur, contact, licence, données personnelles), même s'il manque des éléments.
"""
from __future__ import annotations

import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
TEXT = {".py", ".md", ".toml", ".json", ".js", ".html", ".css", ".yml", ".iss", ".spec", ".txt", ".svg", ""}


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def personal_markers() -> list[str]:
    """E-mail et prénom de l'auteur (lus dans git, pas écrits ici), dossier utilisateur Windows."""
    mail = git("log", "-1", "--format=%ae").decode().strip()
    return [m for m in {mail, Path.home().name} if len(m) > 3 and "noreply" not in mail]


def main(argv: list[str]) -> int:
    from mctracker import brand
    check = "--check" in argv
    dest = Path(next((a for a in argv if not a.startswith("--")), ""))
    problems = []
    if not brand.PUBLISHER or "@" not in brand.CONTACT:
        problems.append("éditeur ou e-mail de contact absent (src/mctracker/brand.py)")
    if not (ROOT / "LICENSE").exists():
        problems.append("fichier LICENSE absent")
    if git("status", "--porcelain").strip():
        problems.append("modifications non enregistrées : seul le dernier commit est copié")
    with tarfile.open(fileobj=io.BytesIO(git("-c", "core.autocrlf=false", "archive", "HEAD"))) as tar:
        for m in tar.getmembers():
            if m.isfile() and Path(m.name).suffix in TEXT:
                text = tar.extractfile(m).read().decode("utf-8", "replace")
                for marker in personal_markers():
                    if marker != brand.CONTACT and re.search(rf"\b{re.escape(marker)}\b", text, re.I):
                        problems.append(f"donnée personnelle dans {m.name}")
        for p in problems:
            print("À RÉGLER :", p)
        if check or problems:
            return int(bool(problems))
        if not dest.name or (dest.exists() and any(dest.iterdir())):
            print("Donner un dossier vide ou inexistant.")
            return 2
        dest.mkdir(parents=True, exist_ok=True)
        tar.extractall(dest, filter="data")
    readme = dest / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("@PUBLISHER@", brand.PUBLISHER)
                      .replace("@CONTACT@", brand.CONTACT), encoding="utf-8", newline="\n")
    print(f"Copie prête dans {dest} (rien n'est publié).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
