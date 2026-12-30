"""tracker.log ne contient jamais le dossier utilisateur (donc le nom du compte Windows) : il est
remplacé par « ~ » dans les messages, les traces d'exception et les piles ; les secrets restent masqués."""
import logging

import pytest

from conftest import FAKE_TOKEN
from mctracker import logsetup

# nom de compte avec espace, point et parenthèses : vérifie l'échappement de la regex
HOME = r"C:\Users\Jean.Dupont (2)"
NAME = "Jean.Dupont"


@pytest.fixture
def tracker_log(tmp_path, monkeypatch):
    """Le vrai setup() du tracker, avec le dossier utilisateur (Windows : USERPROFILE, ailleurs : HOME) = HOME."""
    monkeypatch.setenv("USERPROFILE", HOME)
    monkeypatch.setenv("HOME", HOME)
    path = tmp_path / "logs" / "tracker.log"
    logsetup.setup({}, path)
    yield logging.getLogger("mctracker.test"), path
    root = logging.getLogger("mctracker")
    for h in root.handlers:
        h.close()
    root.handlers.clear()


def read(path):
    for h in logging.getLogger("mctracker").handlers:
        h.flush()
    return path.read_text(encoding="utf-8")


def test_home_replaced_in_messages(tracker_log):
    log, path = tracker_log
    log.info("instance : %s", HOME + r"\AppData\Roaming\ModrinthApp\profiles\Vanilla Plus")
    log.info("glob : %s", "c:/users/jean.dupont (2)/curseforge/minecraft/Instances")       # / et casse
    log.info("repr : %r", HOME + r"\.lunarclient")                                          # \\ doublés
    log.info("dossier seul : %s.", HOME)
    text = read(path)
    assert NAME.lower() not in text.lower()
    assert r"~\AppData\Roaming\ModrinthApp\profiles\Vanilla Plus" in text
    assert "~/curseforge/minecraft/Instances" in text
    assert r"'~\\.lunarclient'" in text
    assert "dossier seul : ~." in text


def test_home_replaced_in_tracebacks(tracker_log):
    log, path = tracker_log
    try:
        open(HOME + r"\AppData\Roaming\.minecraft\logs\absent-" + FAKE_TOKEN + ".log")
    except OSError:
        log.exception("lecture impossible de %s", HOME + r"\.minecraft")
    log.warning("pile", stack_info=True)
    text = read(path)
    assert "Traceback" in text and "FileNotFoundError" in text
    assert r"'~\\AppData\\Roaming" in text                 # chemin de l'exception (repr) masqué
    assert NAME.lower() not in text.lower()
    assert FAKE_TOKEN not in text                         # le masquage des secrets couvre aussi la trace


def test_other_account_with_same_prefix_untouched():
    rx = logsetup.home_pattern(r"C:\Users\jean")
    assert rx is not None
    assert rx.sub("~", r"C:\Users\jean\x C:\Users\jeanne\x C:\Users\jean.dupont\x C:\Users\JEAN.") \
        == r"~\x C:\Users\jeanne\x C:\Users\jean.dupont\x ~."


@pytest.mark.parametrize("home", ["", "/", "C:", "C:\\"])
def test_root_home_masks_nothing(home):
    assert logsetup.home_pattern(home) is None
