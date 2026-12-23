# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""A stand-in for Apple: an RSA key that signs ID tokens in the tests, and a
"Sign in with Apple" key (EC P-256) for the client secret."""

import base64
import json
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

KID = "test-key"
APP_ID = "com.example.app"
SERVICES_ID = "com.example.app.web"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SIGNIN_KEY = ec.generate_private_key(ec.SECP256R1())
SIGNIN_KEY_PEM = SIGNIN_KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def fetch_keys():
    """Replaces apple_id._fetch_keys."""
    return {KID: PRIVATE_KEY.public_key()}


def make_token(private_key=PRIVATE_KEY, kid=KID, alg="RS256", **overrides):
    now = int(time.time())
    claims = {
        "iss": "https://appleid.apple.com",
        "aud": APP_ID,
        "sub": "001234.abcdef.1234",
        "email": "anna@example.com",
        "email_verified": "true",
        "iat": now,
        "exp": now + 600,
    }
    claims.update(overrides)
    claims = {key: value for key, value in claims.items() if value is not None}
    header = _b64(json.dumps({"alg": alg, "kid": kid}).encode())
    payload = _b64(json.dumps(claims).encode())
    signature = private_key.sign(
        f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{header}.{payload}.{_b64(signature)}"
