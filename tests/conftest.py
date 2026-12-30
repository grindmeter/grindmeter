import tomllib

import pytest

from mctracker import config, i18n

FAKE_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJTRUNSRVRfU0VDUkVUIn0.c2lnbmF0dXJlX3NlY3JldA"
FAKE_UUID = "0123456789abcdef0123456789abcdef"
FAKE_USERNAME = "Fake_Player"
SECRETS = (FAKE_TOKEN, FAKE_UUID, "1234567890123456", "client-id-secret")

APPDATA = r"C:\Users\joueur\AppData\Roaming"
MC = APPDATA + r"\.minecraft"


@pytest.fixture
def cfg():
    return tomllib.loads(config.default_config_text())


@pytest.fixture(autouse=True)
def _isolated_user_dirs(tmp_path_factory, monkeypatch):
    """Les tests ne doivent jamais voir les VRAIS dossiers de l'utilisateur (launchers, .minecraft,
    .lunarclient, logs…) : sous Windows, discovery/import/netfallback y trouveraient ses vraies
    instances. APPDATA, LOCALAPPDATA et le dossier personnel pointent vers un dossier vide ;
    les chemins « C:\\Users\\joueur\\… » écrits en dur dans les tests ne servent que de chaînes."""
    home = tmp_path_factory.mktemp("userhome")
    for var, sub_dir in (("APPDATA", "AppData/Roaming"), ("LOCALAPPDATA", "AppData/Local")):
        (home / sub_dir).mkdir(parents=True)
        monkeypatch.setenv(var, str(home / sub_dir))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)
    yield


@pytest.fixture(autouse=True)
def _no_real_input_probe(monkeypatch):
    """Les tests ne lisent jamais le vrai clavier/souris de la machine : sous Windows, un PC inactif depuis
    5 min (utilisateur absent pendant la suite) faisait passer les tests AppCore en AFK au lieu de PLAYING.
    Un test qui veut l'AFK passe son propre AfkDetector à l'Observer."""
    from mctracker import afk, watch
    monkeypatch.setattr(watch, "default_probe", afk.NullInputProbe)
    yield


@pytest.fixture(autouse=True)
def _french():
    """Les tests vérifient les textes français ; la langue est réglée explicitement."""
    i18n.set_language("fr")
    yield
    i18n.set_language("fr")


@pytest.fixture(scope="session", autouse=True)
def _no_windows_path_leaks_in_repo():
    """Garde-fou : un chemin Windows (« C:/x ») interprété comme relatif sous Linux/WSL créerait un dossier
    « C: » à la racine du dépôt (constaté une fois, cause jamais reproduite). Si ça revient, la suite échoue."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    leaked = lambda: [p for p in root.glob("[A-Za-z]:*")]  # noqa: E731
    assert not leaked(), f"dossier parasite avant les tests : {leaked()}"
    yield
    assert not leaked(), f"un test a créé un dossier de chemin Windows dans le dépôt : {leaked()}"
