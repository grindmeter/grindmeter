import re

from mctracker import i18n
from mctracker.i18n import catalog, resolve, set_language, t


def params(text):
    return set(re.findall(r"{(\w+)}", text))


def test_catalogs_have_same_keys_and_params():
    fr, en = catalog("fr"), catalog("en")
    assert fr and set(fr) == set(en)
    for key in fr:
        assert params(fr[key]) == params(en[key]), key


def test_translate_and_params():
    set_language("fr")
    assert t("today.line", time="1h30m") == "Aujourd'hui : 1h30m de jeu"
    set_language("en")
    assert t("today.line", time="1h30m") == "Today: 1h30m played"


def test_missing_key_falls_back(monkeypatch):
    set_language("fr")
    assert t("pas.une.cle") == "pas.une.cle"
    monkeypatch.setattr(i18n, "catalog", lambda lang: {"x": "en"} if lang == "en" else {})
    assert t("x") == "en"


def test_bad_params_do_not_raise():
    set_language("fr")
    assert t("today.line") == "Aujourd'hui : {time} de jeu"
    assert t("state.error", wrong=1) == "Erreur : {error}"


def test_resolve():
    assert resolve("fr") == "fr" and resolve("fr-FR") == "fr" and resolve("EN_us") == "en"
    assert resolve("de") == "en"
    assert resolve("auto") in i18n.SUPPORTED and resolve(None) in i18n.SUPPORTED


def test_system_language(monkeypatch):
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: ("fr_FR", "UTF-8"))
    monkeypatch.setattr(i18n.sys, "platform", "linux")
    assert i18n.system_language() == "fr"
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: (None, None))
    assert i18n.system_language() == "en"
