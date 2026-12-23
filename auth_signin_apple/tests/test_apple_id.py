# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import json
import time
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from odoo.tests import BaseCase

from .. import apple_id
from . import token_fixtures as fx


def _b64decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class TestAppleId(BaseCase):
    def setUp(self):
        super().setUp()
        apple_id._cache.update(keys={}, expires=0.0, fetched=0.0)
        patcher = patch.object(apple_id, "_fetch_keys", fx.fetch_keys)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_valid_token(self):
        nonce = apple_id.nonce_hash("random")
        claims = apple_id.verify(fx.make_token(nonce=nonce), [fx.APP_ID], nonce=nonce)
        self.assertEqual(claims["sub"], "001234.abcdef.1234")

    def test_rejected_tokens(self):
        other_key = fx.rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = int(time.time())
        cases = {
            "another client": (fx.make_token(aud="another.app"), None),
            "another issuer": (fx.make_token(iss="https://evil.example"), None),
            "expired": (fx.make_token(exp=now - 3600), None),
            "wrong signature": (fx.make_token(private_key=other_key), None),
            "wrong algorithm": (fx.make_token(alg="HS256"), None),
            "no nonce": (fx.make_token(), "expected"),
            "wrong nonce": (fx.make_token(nonce="other"), "expected"),
            "malformed": ("not-a-token", None),
        }
        for label, (token, nonce) in cases.items():
            with self.subTest(label), self.assertRaises(apple_id.TokenError):
                apple_id.verify(token, [fx.APP_ID], nonce=nonce)

    def test_client_secret(self):
        for text in (fx.SIGNIN_KEY_PEM, "".join(fx.SIGNIN_KEY_PEM.splitlines()[1:-1])):
            key = apple_id.load_private_key(text)
            secret = apple_id.client_secret("TEAM", "KEY", key, fx.SERVICES_ID)
            header_part, payload_part, signature_part = secret.split(".")
            self.assertEqual(
                json.loads(_b64decode(header_part)), {"alg": "ES256", "kid": "KEY"}
            )
            claims = json.loads(_b64decode(payload_part))
            self.assertEqual(claims["iss"], "TEAM")
            self.assertEqual(claims["sub"], fx.SERVICES_ID)
            self.assertEqual(claims["aud"], "https://appleid.apple.com")
            signature = _b64decode(signature_part)
            self.assertEqual(len(signature), 64)
            der = encode_dss_signature(
                int.from_bytes(signature[:32], "big"),
                int.from_bytes(signature[32:], "big"),
            )
            fx.SIGNIN_KEY.public_key().verify(
                der,
                f"{header_part}.{payload_part}".encode(),
                ec.ECDSA(hashes.SHA256()),
            )
