# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import UTC, datetime, timedelta

from odoo.tests import BaseCase, tagged

from odoo.addons.auth_native_app_base.controllers.main import client_data_hash

from ..app_attest import AttestationError, cbor_loads, verify_attestation
from .attest_fixtures import APP_ID, FakeAppleAuthority, cbor_dumps


@tagged("post_install", "-at_install")
class TestAppAttest(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.authority = FakeAppleAuthority()
        cls.client_data = client_data_hash("challenge", "ann@example.com", "Ann")

    def verify(self, attestation, key_id, **kwargs):
        kwargs.setdefault("client_data", self.client_data)
        kwargs.setdefault("app_id", APP_ID)
        return verify_attestation(
            attestation,
            key_id,
            kwargs.pop("client_data"),
            kwargs.pop("app_id"),
            self.authority.root_pem,
            **kwargs,
        )

    def test_cbor_round_trip(self):
        value = {"fmt": "x", "list": [1, -2, b"\x00" * 300, "ü"], 70000: {}}
        self.assertEqual(cbor_loads(cbor_dumps(value)), value)

    def test_valid_production_attestation(self):
        attestation, key_id = self.authority.attest(self.client_data)
        verified = self.verify(attestation, key_id)
        self.assertEqual(verified.environment, "production")
        self.assertEqual(verified.key_id, key_id)
        self.assertEqual(len(verified.public_key), 65)
        self.assertEqual(verified.receipt, b"receipt")

    def test_development_needs_to_be_allowed(self):
        attestation, key_id = self.authority.attest(self.client_data, development=True)
        with self.assertRaisesRegex(AttestationError, "development"):
            self.verify(attestation, key_id)
        verified = self.verify(attestation, key_id, allow_development=True)
        self.assertEqual(verified.environment, "development")

    def test_other_client_data_is_rejected(self):
        """An attestation for one account can't sign up another one."""
        attestation, key_id = self.authority.attest(self.client_data)
        other = client_data_hash("challenge", "eve@example.com", "Ann")
        with self.assertRaisesRegex(AttestationError, "Nonce"):
            self.verify(attestation, key_id, client_data=other)

    def test_other_app_is_rejected(self):
        attestation, key_id = self.authority.attest(
            self.client_data, app_id="TEAMID1234.com.example.Other"
        )
        with self.assertRaisesRegex(AttestationError, "another app"):
            self.verify(attestation, key_id)

    def test_other_key_id_is_rejected(self):
        attestation, _key_id = self.authority.attest(self.client_data)
        with self.assertRaisesRegex(AttestationError, "Key identifier"):
            self.verify(attestation, b"\x01" * 32)

    def test_used_key_counter_is_rejected(self):
        attestation, key_id = self.authority.attest(self.client_data, counter=1)
        with self.assertRaisesRegex(AttestationError, "Counter"):
            self.verify(attestation, key_id)

    def test_other_certificate_authority_is_rejected(self):
        """Attestations not signed by the configured root (Apple's) are rejected."""
        attestation, key_id = FakeAppleAuthority().attest(self.client_data)
        with self.assertRaisesRegex(AttestationError, "signature"):
            self.verify(attestation, key_id)

    def test_expired_certificate_is_rejected(self):
        attestation, key_id = self.authority.attest(self.client_data)
        later = datetime.now(UTC) + timedelta(days=400)
        with self.assertRaisesRegex(AttestationError, "expired"):
            self.verify(attestation, key_id, now=later)

    def test_garbage_is_rejected(self):
        with self.assertRaises(AttestationError):
            self.verify(b"\xff\x00garbage", b"\x00" * 32)
        with self.assertRaises(AttestationError):
            self.verify(cbor_dumps({"fmt": "packed"}), b"\x00" * 32)
