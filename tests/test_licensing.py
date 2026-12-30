import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mctracker import features, licensing
from mctracker.licensing import LicenseError, b64e

NOW = 1_800_000_000.0


@pytest.fixture(scope="module")
def key():
    return Ed25519PrivateKey.generate()


def pub(key):
    return b64e(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def token(key, **payload):
    body = json.dumps({"v": 1, "tier": "pro", "id": "lic-1", "exp": None, **payload}).encode()
    return f"PT1.{b64e(body)}.{b64e(key.sign(body))}"


def test_valid_token(key):
    lic = licensing.verify(token(key), pub(key), NOW)
    assert (lic.tier, lic.id, lic.expires) == ("pro", "lic-1", None)


def test_expiry(key):
    tk = token(key, exp=NOW + 10)
    assert licensing.verify(tk, pub(key), NOW).expires == NOW + 10
    with pytest.raises(LicenseError) as e:
        licensing.verify(tk, pub(key), NOW + 10)
    assert e.value.code == "expired"


def test_forged_or_tampered(key):
    other = Ed25519PrivateKey.generate()
    with pytest.raises(LicenseError) as e:
        licensing.verify(token(other), pub(key), NOW)
    assert e.value.code == "bad_signature"
    head, body, sig = token(key).split(".")
    forged = json.dumps({"v": 1, "tier": "pro", "id": "autre"}).encode()
    with pytest.raises(LicenseError) as e:
        licensing.verify(f"{head}.{b64e(forged)}.{sig}", pub(key), NOW)
    assert e.value.code == "bad_signature"


@pytest.mark.parametrize("bad", ["", "abc", "PT1.x", "PT2.a.b", "PT1.!!!.???"])
def test_malformed(key, bad):
    with pytest.raises(LicenseError) as e:
        licensing.verify(bad, pub(key), NOW)
    assert e.value.code == "malformed"


def test_unsupported_payload(key):
    for payload in ({"tier": "gold"}, {"v": 2}, {"exp": "demain"}):
        with pytest.raises(LicenseError) as e:
            licensing.verify(token(key, **payload), pub(key), NOW)
        assert e.value.code == "unsupported"


def test_no_embedded_key_means_nothing_valid(key):
    assert licensing.PUBLIC_KEY is None
    with pytest.raises(LicenseError) as e:
        licensing.verify(token(key), None, NOW)
    assert e.value.code == "no_key"


def test_current_never_raises(key):
    assert licensing.current(None) is licensing.FREE
    assert licensing.current("n'importe quoi", pub(key), NOW) is licensing.FREE
    assert licensing.current(token(key), pub(key), NOW).tier == "pro"


def test_phase1_everything_free():
    assert features.PAID_ENABLED is False
    assert all(features.has(f, licensing.FREE) for f in features.CATALOG)     # phase 1 : tout est ouvert
    assert features.has("n_importe_quoi")


def test_gating_when_enabled(key, monkeypatch):
    monkeypatch.setattr(features, "PAID_ENABLED", True)
    monkeypatch.setitem(features.REQUIRED_TIER, "x", "pro")
    pro = licensing.verify(token(key, exp=NOW + 10), pub(key), NOW)
    assert not features.has("x", licensing.FREE, now=NOW)
    assert features.has("x", pro, now=NOW)
    assert not features.has("x", pro, now=NOW + 11)      # expirée entre-temps
    assert features.has("libre", licensing.FREE, now=NOW)
