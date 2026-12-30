"""Licence hors ligne : jeton signé Ed25519, vérifié avec la clé publique embarquée.

Format : `PT1.<payload JSON en base64url>.<signature en base64url>` ; la signature porte sur
les octets du payload. Payload : {"v": 1, "tier": "pro", "id": "<identifiant opaque>",
"exp": <epoch UTC> | null}. Aucune donnée personnelle dedans, aucun appel réseau.

Phase 1 : rien n'est payant (voir features.py) ; ce module n'est consulté que par `features`.
La clé privée n'est jamais dans le dépôt ; `PUBLIC_KEY` reste vide tant qu'aucune licence n'est
vendue (alors aucun jeton n'est valide).
"""
from __future__ import annotations

import base64
import binascii
import json
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PREFIX = "PT1"
TIERS = ("free", "pro")
PUBLIC_KEY: str | None = None          # base64url des 32 octets de la clé publique (à renseigner)


class LicenseError(Exception):
    """`code` : malformed | no_key | bad_signature | unsupported | expired."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class License:
    tier: str
    id: str
    expires: float | None

    def expired(self, now: float) -> bool:
        return self.expires is not None and now >= self.expires


FREE = License("free", "", None)


def b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64d(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise LicenseError("malformed", "base64 invalide") from exc


def verify(token: str, public_key: str | None = None, now: float | None = None) -> License:
    """Retourne la licence si le jeton est authentique et non expiré, sinon LicenseError."""
    key_text = public_key if public_key is not None else PUBLIC_KEY
    if not key_text:
        raise LicenseError("no_key", "aucune clé publique embarquée")
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("malformed", "format inattendu")
    payload, sig = b64d(parts[1]), b64d(parts[2])
    try:
        Ed25519PublicKey.from_public_bytes(b64d(key_text)).verify(sig, payload)
    except InvalidSignature as exc:
        raise LicenseError("bad_signature") from exc
    except ValueError as exc:
        raise LicenseError("no_key", "clé publique invalide") from exc
    try:
        data = json.loads(payload)
        tier, lid, exp = data["tier"], data.get("id", ""), data.get("exp")
        ok = data.get("v") == 1 and tier in TIERS and isinstance(lid, str) and (
            exp is None or (isinstance(exp, (int, float)) and not isinstance(exp, bool)))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LicenseError("malformed", "payload illisible") from exc
    if not ok:
        raise LicenseError("unsupported", "version ou palier inconnu")
    lic = License(tier, lid, float(exp) if exp is not None else None)
    if lic.expired(time.time() if now is None else now):
        raise LicenseError("expired")
    return lic


def current(token: str | None, public_key: str | None = None, now: float | None = None) -> License:
    """Licence effective d'un jeton stocké : jeton absent, invalide ou expiré = gratuit."""
    if not token:
        return FREE
    try:
        return verify(token, public_key, now)
    except LicenseError:
        return FREE
