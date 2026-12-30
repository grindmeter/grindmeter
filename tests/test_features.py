"""Freemium : le découpage vit dans features.CATALOG (un seul endroit), inactif tant que PAID_ENABLED est faux."""
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mctracker import features, licensing
from mctracker.api import WindowApi

from test_licensing import pub, token
from test_window_api import env  # noqa: F401 (fixture)

# Principe n° 1 de docs/FREEMIUM.md : ces fonctions ne passent JAMAIS en payant.
FREE_FOREVER = {"tracking", "all_launchers", "history_import", "basic_stats", "settings", "export_csv",
                "manual_backup"}


@pytest.fixture(scope="module")
def key():
    return Ed25519PrivateKey.generate()


def test_free_forever_features_are_never_paid():
    for name in FREE_FOREVER:
        assert features.CATALOG[name] == features.FREE
        assert name not in features.REQUIRED_TIER


def test_catalog_is_the_single_source_and_tiers_are_valid():
    assert set(features.CATALOG.values()) <= set(features.TIER_RANK)
    assert features.REQUIRED_TIER == {k: v for k, v in features.CATALOG.items() if v != features.FREE}
    assert features.REQUIRED_TIER, "au moins une fonction Plus déclarée"
    assert features.tier_of("inconnue") == features.FREE


def test_phase1_everything_is_available_without_license():
    assert features.PAID_ENABLED is False
    for name in features.CATALOG:
        assert features.has(name, licensing.FREE)
        features.require(name, licensing.FREE)                    # ne lève jamais
    assert all(f["available"] for f in features.listing())


def test_when_enabled_plus_features_need_a_valid_license(monkeypatch, key):
    monkeypatch.setattr(features, "PAID_ENABLED", True)
    now = 1_800_000_000.0
    pro = licensing.verify(token(key, exp=now + 10), pub(key), now)
    for name, tier in features.CATALOG.items():
        if tier == features.FREE:
            assert features.has(name, licensing.FREE, now=now)           # le gratuit reste gratuit
        else:
            assert not features.has(name, licensing.FREE, now=now)
            assert features.has(name, pro, now=now)
            assert not features.has(name, pro, now=now + 11)             # expirée
            with pytest.raises(features.FeatureLocked) as e:
                features.require(name, licensing.FREE, now=now)
            assert e.value.feature == name and e.value.tier == features.PRO


def test_moving_a_feature_between_tiers_is_one_line(monkeypatch):
    monkeypatch.setattr(features, "PAID_ENABLED", True)
    monkeypatch.setitem(features.CATALOG, "export_csv", features.PRO)
    monkeypatch.setattr(features, "REQUIRED_TIER", {k: v for k, v in features.CATALOG.items() if v != "free"})
    assert not features.has("export_csv", licensing.FREE)


def test_api_plan_and_license_roundtrip(env, monkeypatch, key):
    api = WindowApi(env)
    plan = api.get_plan()
    assert plan["paid_enabled"] is False and plan["tier"] == "free" and all(f["available"] for f in plan["features"])
    assert api.set_license("n'importe quoi")["code"] == "no_key"          # PUBLIC_KEY vide : aucun jeton valide
    monkeypatch.setattr(licensing, "PUBLIC_KEY", pub(key))
    monkeypatch.setattr(features, "PAID_ENABLED", True)
    assert api.set_license("PT1.@@.@@")["code"] == "malformed"
    assert api.set_license(token(key, exp=time.time() - 5))["code"] == "expired"
    assert api.set_license("x" * 5000)["code"] == "malformed"
    assert env.settings.get("license") is None                              # rien de stocké en cas d'échec
    plan = api.set_license(token(key))
    assert plan["tier"] == "pro" and plan["paid_enabled"] and all(f["available"] for f in plan["features"])
    other = Ed25519PrivateKey.generate()
    assert api.set_license(token(other))["code"] == "bad_signature"
    assert api.get_plan()["tier"] == "pro"                                  # la licence valide est conservée
    plan = api.set_license("")
    assert plan["tier"] == "free" and not all(f["available"] for f in plan["features"])


def test_locked_labels_exist_in_both_languages():
    from mctracker import i18n
    for lang in ("fr", "en"):
        cat = i18n.catalog(lang)
        for name in features.REQUIRED_TIER:
            assert cat.get(f"ui.feat.{name}"), (lang, name)
