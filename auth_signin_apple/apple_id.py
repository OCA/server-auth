# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Sign in with Apple on the server, without an Apple library:

- verify Apple's ID tokens (a JWT signed with RS256) against the keys Apple publishes;
- sign the client secret (a JWT signed with ES256 by the "Sign in with Apple" key);
- exchange an authorization code for a refresh token, and revoke it.

https://developer.apple.com/documentation/sign_in_with_apple/sign_in_with_apple_rest_api
"""

import base64
import hashlib
import json
import threading
import time

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

ISSUER = "https://appleid.apple.com"
KEYS_URL = "https://appleid.apple.com/auth/keys"
AUTHORIZE_URL = "https://appleid.apple.com/auth/authorize"
TOKEN_URL = "https://appleid.apple.com/auth/token"  # nosec B105: a URL
REVOKE_URL = "https://appleid.apple.com/auth/revoke"
# Tolerated difference between Apple's clock and ours (seconds).
CLOCK_SKEW = 300
# A token with an unknown key id refetches the keys, at most this often (seconds).
REFETCH_INTERVAL = 60
# Apple's keys may be cached this long (seconds): Apple sends no Cache-Control.
KEYS_MAX_AGE = 3600
# The client secret is made for each call, so it may be short-lived (seconds).
CLIENT_SECRET_LIFETIME = 300
TIMEOUT = 10


class TokenError(Exception):
    """The token is not a valid Apple ID token for us."""


_lock = threading.Lock()
_cache = {"keys": {}, "expires": 0.0, "fetched": 0.0}


def _b64decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _fetch_keys():
    """Apple's current signing keys by key id."""
    response = requests.get(KEYS_URL, timeout=TIMEOUT)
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
    return keys


def _public_key(kid, now):
    with _lock:
        expired = now >= _cache["expires"]
        unknown = kid not in _cache["keys"]
        if expired or (unknown and now - _cache["fetched"] >= REFETCH_INTERVAL):
            _cache.update(keys=_fetch_keys(), expires=now + KEYS_MAX_AGE, fetched=now)
        key = _cache["keys"].get(kid)
    if key is None:
        raise TokenError("unknown signing key")
    return key


def nonce_hash(nonce):
    """What Apple puts in the token's nonce claim for a nonce the app made: the app
    passes the SHA-256 of its random nonce to Apple (the usual convention)."""
    return hashlib.sha256(str(nonce).encode()).hexdigest()


def verify(token, audiences, nonce=None, now=None):
    """Returns the claims of ``token`` if Apple signed it for one of ``audiences``
    (the app's bundle id, the website's Services ID), it is still valid and, if
    given, carries ``nonce``. Raises TokenError otherwise, and
    requests.RequestException if Apple's keys can't be loaded."""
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

    if claims.get("iss") != ISSUER:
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
    if nonce is not None and claims.get("nonce") != nonce:
        raise TokenError("wrong nonce")
    return claims


def load_private_key(text):
    """The "Sign in with Apple" key (.p8): the PEM file, or only its base64 body on
    one line (as it fits into the .env file)."""
    text = (text or "").strip().replace("\\n", "\n")
    if "BEGIN" not in text:
        body = "".join(text.split())
        lines = [body[i : i + 64] for i in range(0, len(body), 64)]
        text = "\n".join(
            ["-----BEGIN PRIVATE KEY-----", *lines, "-----END PRIVATE KEY-----"]
        )
    key = serialization.load_pem_private_key(text.encode(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise TypeError("not an EC key")
    return key


def client_secret(team_id, key_id, private_key, client_id, now=None):
    """The client secret for Apple's token and revoke endpoints: a JWT (ES256)
    signed with the "Sign in with Apple" key, for ``client_id`` (bundle id or
    Services ID)."""
    now = int(time.time() if now is None else now)
    header = {"alg": "ES256", "kid": key_id}
    claims = {
        "iss": team_id,
        "iat": now,
        "exp": now + CLIENT_SECRET_LIFETIME,
        "aud": ISSUER,
        "sub": client_id,
    }
    signing_input = (
        f"{_b64encode(json.dumps(header).encode())}."
        f"{_b64encode(json.dumps(claims).encode())}"
    )
    der = private_key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    # JWS wants r and s, 32 bytes each, not the DER sequence.
    r, s = decode_dss_signature(der)
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"{signing_input}.{_b64encode(signature)}"


def exchange_code(code, client_id, secret, redirect_uri=None):
    """Exchanges an authorization code for Apple's tokens (the refresh token is
    what revoking needs). Raises requests.RequestException on failure."""
    data = {
        "client_id": client_id,
        "client_secret": secret,
        "code": code,
        "grant_type": "authorization_code",
    }
    if redirect_uri:
        data["redirect_uri"] = redirect_uri
    response = requests.post(TOKEN_URL, data=data, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def revoke(refresh_token, client_id, secret):
    """Revokes the user's Apple sign-in for us (account deletion). Raises
    requests.RequestException on failure."""
    response = requests.post(
        REVOKE_URL,
        data={
            "client_id": client_id,
            "client_secret": secret,
            "token": refresh_token,
            "token_type_hint": "refresh_token",
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()
