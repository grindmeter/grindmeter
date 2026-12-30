"""La page « Ce que l'appli lit » : toutes les clés existent en FR et EN, et les promesses tiennent."""
import re
from importlib import resources
from pathlib import Path

from mctracker import i18n

SRC = Path(__file__).resolve().parent.parent / "src" / "mctracker"
JS = (SRC / "web" / "static" / "shell.js").read_text(encoding="utf-8")


def _ids(name):
    return re.search(rf"const {name} = \[(.*?)\];", JS, re.S).group(1).replace('"', "").replace(" ", "").split(",")


def test_every_privacy_key_exists_in_both_languages():
    reads, never = _ids("PRIV_READS"), _ids("PRIV_NEVER")
    keys = [f"ui.priv.read.{i}" for i in reads] + [f"ui.priv.never.{i}" for i in never]
    keys += ["ui.tab.privacy", "ui.priv.title", "ui.priv.lead", "ui.priv.reads", "ui.priv.never",
             "ui.priv.stored", "ui.priv.stored.body", "ui.priv.network", "ui.priv.network.body"]
    for lang in ("fr", "en"):
        cat = i18n.catalog(lang)
        missing = [k for k in keys if not cat.get(k)]
        assert not missing, (lang, missing)


def test_pane_and_tab_are_wired():
    html = (SRC / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="pane-privacy"' in html and '"privacy", "ui.tab.privacy"' in JS


def test_promises_hold_in_code():
    """« jamais la ligne de commande / le cwd » et « aucune requête hors DNS » (garde-fous grossiers)."""
    detect = "".join(p.read_text(encoding="utf-8") for p in (SRC / "detect").glob("*.py"))
    assert ".cmdline(" not in detect and ".cwd(" not in detect
    banned = ("urllib.request", "import requests", "http.client", "urlopen(", "smtplib")
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not any(b in text for b in banned), path


def test_texts_match_behaviour():
    """Textes alignés sur le code (COHERENCE § 4) : chat/pseudo « jamais enregistrés » (ils sont dans les logs
    lus), valeur Run du démarrage auto, dossier utilisateur masqué dans tracker.log, DNS de la liste en repli."""
    readme = (SRC.parent.parent / "README.md").read_text(encoding="utf-8")
    assert "ni ton pseudo, ni le chat" not in readme and "username or chat. It" not in readme
    assert "n'enregistre jamais ton pseudo ni le chat" in readme and "never records your username or chat" in readme
    for lang in ("fr", "en"):
        cat = i18n.catalog(lang)
        stored, net = cat["ui.priv.stored.body"], cat["ui.priv.network.body"]
        assert "CurrentVersion\\Run" in stored and "~" in stored, lang
        assert "server list" in net or "liste de serveurs" in net, lang
        assert "Run" in cat["ui.priv.read.registry"], lang
    for text in (readme,):
        assert "la seule requête réseau" not in text and "the only network request" not in text
