# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Verifies Google ID tokens (OpenID Connect, a JWT signed with RS256) on the server,
against the public keys Google publishes. No Google library needed.

https://developers.google.com/identity/sign-in/ios/backend-auth
"""

import base64
import json
import threading
import time

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
# Tolerated difference between Google's clock and ours (seconds).
CLOCK_SKEW = 300
# A token with an unknown key id refetches the keys, at most this often (seconds).
REFETCH_INTERVAL = 60


class TokenError(Exception):
    """The token is not a valid Google ID token for us."""


_lock = threading.Lock()
_cache = {"keys": {}, "expires": 0.0, "fetched": 0.0}


def _b64decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _fetch_keys():
    """Google's current signing keys by key id, and how long they may be cached."""
    response = requests.get(CERTS_URL, timeout=10)
    response.raise_for_status()
    keys = {}
    for jwk in response.json().get("keys", []):
        if jwk.get("kty") != "RSA" or not jwk.get("kid"):
            continue
        numbers = rsa.RSAPublicNumbers(
            int.from_bytes(_b64decode(jwk["e"]), "big"),
            int.from_bytes(_b64decode(jwk["n"]), "big"),
        )
        keys[jwk["kid"]] = numbers.public_key()
    max_age = 3600
    for directive in response.headers.get("Cache-Control", "").split(","):
        name, _sep, value = directive.strip().partition("=")
        if name == "max-age" and value.isdigit():
            max_age = int(value)
    return keys, max_age


def _public_key(kid, now):
    with _lock:
        expired = now >= _cache["expires"]
        unknown = kid not in _cache["keys"]
        if expired or (unknown and now - _cache["fetched"] >= REFETCH_INTERVAL):
            keys, max_age = _fetch_keys()
            _cache.update(keys=keys, expires=now + max_age, fetched=now)
        key = _cache["keys"].get(kid)
    if key is None:
        raise TokenError("unknown signing key")
    return key


def verify(token, audiences, now=None):
    """Returns the claims of ``token`` if Google signed it for one of ``audiences``
    (our OAuth client ids) and it is still valid. Raises TokenError otherwise, and
    requests.RequestException if Google's keys can't be loaded."""
    now = time.time() if now is None else now
    try:
        header_part, payload_part, signature_part = str(token).split(".")
        header = json.loads(_b64decode(header_part))
        claims = json.loads(_b64decode(payload_part))
        signature = _b64decode(signature_part)
    except ValueError as error:  # also binascii.Error, JSON and Unicode errors
        raise TokenError("malformed token") from error
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise TokenError("malformed token")
    if header.get("alg") != "RS256":
        raise TokenError("unexpected algorithm")

    key = _public_key(header.get("kid"), now)
    try:
        key.verify(
            signature,
            f"{header_part}.{payload_part}".encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except InvalidSignature as error:
        raise TokenError("invalid signature") from error

    if claims.get("iss") not in ISSUERS:
        raise TokenError("unexpected issuer")
    if claims.get("aud") not in audiences:
        raise TokenError("token is for another client")
    expires, issued = claims.get("exp"), claims.get("iat")
    if not isinstance(expires, (int, float)) or expires + CLOCK_SKEW < now:
        raise TokenError("token expired")
    if isinstance(issued, (int, float)) and issued - CLOCK_SKEW > now:
        raise TokenError("token issued in the future")
    if not claims.get("sub") or not isinstance(claims["sub"], str):
        raise TokenError("no subject")
    return claims
