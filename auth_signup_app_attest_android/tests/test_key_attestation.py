# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib

from odoo.tests import BaseCase
from odoo.tools import file_open

from odoo.addons.auth_native_app_base.controllers.main import client_data_hash

from .. import key_attestation
from ..controllers.main import ROOTS_PATH
from ..key_attestation import AttestationError, verify_chain
from .key_fixtures import (
    PACKAGE_NAME,
    SIGNATURE_DIGEST,
    FakeGoogleAuthority,
    explicit,
)


class TestKeyAttestation(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.authority = FakeGoogleAuthority()

    def setUp(self):
        super().setUp()
        self.client_data = client_data_hash("c", "ann@example.com", "Ann")

    def verify(self, chain, **kwargs):
        arguments = {
            "client_data": self.client_data,
            "package_name": PACKAGE_NAME,
            "signature_digests": [SIGNATURE_DIGEST],
            "root_public_keys": self.authority.root_public_keys,
        }
        arguments.update(kwargs)
        return verify_chain(chain, **arguments)

    def test_valid_chain(self):
        chain = self.authority.chain(self.client_data)
        verified = self.verify(chain)
        self.assertEqual(verified.security_level, "tee")
        self.assertEqual(verified.package_names, (PACKAGE_NAME,))
        self.assertTrue(verified.verified_boot)
        self.assertEqual(verified.key_id, hashlib.sha256(verified.public_key).digest())
        strongbox = self.verify(
            self.authority.chain(self.client_data, security_level=2)
        )
        self.assertEqual(strongbox.security_level, "strongbox")

    def test_digest_formats(self):
        chain = self.authority.chain(self.client_data)
        colons = ":".join(
            SIGNATURE_DIGEST[index : index + 2] for index in range(0, 64, 2)
        ).upper()
        self.verify(chain, signature_digests=[colons])
        self.assertEqual(key_attestation.normalize_digest(colons), SIGNATURE_DIGEST)

    def test_other_root_is_rejected(self):
        other = FakeGoogleAuthority()
        with self.assertRaisesRegex(AttestationError, "Google attestation root"):
            self.verify(other.chain(self.client_data))

    def test_broken_chain_is_rejected(self):
        chain = self.authority.chain(self.client_data)
        other = FakeGoogleAuthority()
        with self.assertRaisesRegex(AttestationError, "broken"):
            self.verify([chain[0], other.intermediate_der(), chain[2]])

    def test_expired_intermediate_is_rejected(self):
        expired = FakeGoogleAuthority(intermediate_days=-1)
        with self.assertRaisesRegex(AttestationError, "expired"):
            self.verify(
                expired.chain(self.client_data),
                root_public_keys=expired.root_public_keys,
            )

    def test_revoked_certificate_is_rejected(self):
        chain = self.authority.chain(self.client_data)
        serial = format(self.authority.intermediate.serial_number, "x")
        with self.assertRaisesRegex(AttestationError, "revoked"):
            self.verify(chain, revoked_serials={serial})

    def test_other_challenge_is_rejected(self):
        chain = self.authority.chain(b"\x00" * 32)
        with self.assertRaisesRegex(AttestationError, "Challenge"):
            self.verify(chain)

    def test_software_key_is_rejected(self):
        chain = self.authority.chain(self.client_data, security_level=0)
        with self.assertRaisesRegex(AttestationError, "hardware-backed"):
            self.verify(chain)

    def test_unlocked_device(self):
        unlocked = self.authority.chain(self.client_data, device_locked=False)
        with self.assertRaisesRegex(AttestationError, "unlocked"):
            self.verify(unlocked)
        unverified = self.authority.chain(self.client_data, boot_state=2)
        with self.assertRaisesRegex(AttestationError, "unlocked"):
            self.verify(unverified)
        # Allowed when verified boot is not required, and reported.
        verified = self.verify(unlocked, require_verified_boot=False)
        self.assertFalse(verified.verified_boot)

    def test_emulator_allowed_only_with_flag(self):
        emulator = FakeGoogleAuthority().chain(
            self.client_data, security_level=0, device_locked=False, boot_state=2
        )
        with self.assertRaisesRegex(AttestationError, "Google attestation root"):
            self.verify(emulator)
        verified = self.verify(emulator, allow_emulator=True)
        self.assertEqual(verified.security_level, "software")
        self.assertFalse(verified.verified_boot)
        # The challenge is still checked.
        with self.assertRaisesRegex(AttestationError, "Challenge"):
            self.verify(emulator, client_data=b"\x00" * 32, allow_emulator=True)

    def test_other_app_is_rejected(self):
        chain = self.authority.chain(self.client_data, package_name="com.evil.app")
        with self.assertRaisesRegex(AttestationError, "another app"):
            self.verify(chain)
        repackaged = self.authority.chain(
            self.client_data, signing_certificate=b"someone else's certificate"
        )
        with self.assertRaisesRegex(AttestationError, "signed"):
            self.verify(repackaged)
        # Not set up: nothing is accepted.
        with self.assertRaisesRegex(AttestationError, "signed"):
            self.verify(self.authority.chain(self.client_data), signature_digests=[])

    def test_garbage_is_rejected(self):
        with self.assertRaises(AttestationError):
            self.verify([b"not a certificate", b"neither"])
        with self.assertRaises(AttestationError):
            self.verify(self.authority.chain(self.client_data)[:1])
        with self.assertRaises(AttestationError):
            key_attestation.parse_key_description(b"\x30\x03\x02\x01")

    def test_multi_byte_tags(self):
        element, rest = key_attestation.der_read(explicit(709, b"\x05\x00"))
        self.assertEqual((element.tag_class, element.tag, rest), (2, 709, b""))

    def test_google_roots_are_bundled(self):
        with file_open(ROOTS_PATH, "rb") as roots_file:
            self.assertEqual(len(key_attestation.load_roots(roots_file.read())), 2)
