# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""A stand-in for Google: an RSA key that signs ID tokens in the tests."""

import base64
import json
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

KID = "test-key"
AUDIENCE = "ios-client.apps.googleusercontent.com"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def fetch_keys():
    """Replaces google_id_token._fetch_keys."""
    return {KID: PRIVATE_KEY.public_key()}, 3600


def make_token(private_key=PRIVATE_KEY, kid=KID, alg="RS256", **overrides):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": AUDIENCE,
        "sub": "1234567890",
        "email": "anna@example.com",
        "email_verified": True,
        "name": "Anna Beispiel",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    claims = {key: value for key, value in claims.items() if value is not None}
    header = _b64(json.dumps({"alg": alg, "kid": kid}).encode())
    payload = _b64(json.dumps(claims).encode())
    signature = private_key.sign(
        f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{header}.{payload}.{_b64(signature)}"
