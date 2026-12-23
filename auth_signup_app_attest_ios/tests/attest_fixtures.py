# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Builds App Attest attestations signed by a test certificate authority, shaped like
Apple's: root CA -> intermediate CA -> credential certificate with the nonce
extension."""

import hashlib
import os
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ..app_attest import AAGUID_DEVELOPMENT, AAGUID_PRODUCTION, NONCE_OID

APP_ID = "TEAMID1234.com.example.App"


def cbor_dumps(value):
    """Minimal CBOR encoder for the test attestations."""

    def head(major, argument):
        if argument < 24:
            return bytes([major << 5 | argument])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if argument < 1 << (8 * size):
                return bytes([major << 5 | info]) + argument.to_bytes(size, "big")
        raise ValueError(argument)

    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode()
        return head(3, len(raw)) + raw
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor_dumps(item) for item in value)
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(
            cbor_dumps(key) + cbor_dumps(item) for key, item in value.items()
        )
    raise TypeError(value)


def _name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _certificate(subject, issuer, public_key, signing_key, ca, extensions=(), days=365):
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(subject))
        .issuer_name(_name(issuer))
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    for extension in extensions:
        builder = builder.add_extension(extension, critical=False)
    return builder.sign(signing_key, hashes.SHA384() if ca else hashes.SHA256())


class FakeAppleAuthority:
    def __init__(self):
        self.root_key = ec.generate_private_key(ec.SECP384R1())
        self.root = _certificate(
            "Test Root", "Test Root", self.root_key.public_key(), self.root_key, ca=True
        )
        self.intermediate_key = ec.generate_private_key(ec.SECP384R1())
        self.intermediate = _certificate(
            "Test Intermediate",
            "Test Root",
            self.intermediate_key.public_key(),
            self.root_key,
            ca=True,
        )

    @property
    def root_pem(self):
        return self.root.public_bytes(serialization.Encoding.PEM)

    def attest(
        self,
        client_data,
        app_id=APP_ID,
        development=False,
        counter=0,
        nonce=None,
        key_id=None,
        credential_days=365,
    ):
        """An attestation like DCAppAttestService.attestKey's.

        Returns (attestation, key_id)."""
        credential_key = ec.generate_private_key(ec.SECP256R1())
        public_point = credential_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        real_key_id = hashlib.sha256(public_point).digest()
        credential_id = key_id or real_key_id
        auth_data = (
            hashlib.sha256(app_id.encode()).digest()
            + b"\x40"
            + counter.to_bytes(4, "big")
            + (AAGUID_DEVELOPMENT if development else AAGUID_PRODUCTION)
            + len(credential_id).to_bytes(2, "big")
            + credential_id
            + os.urandom(77)  # COSE public key, not checked
        )
        nonce = nonce or hashlib.sha256(auth_data + client_data).digest()
        nonce_extension = x509.UnrecognizedExtension(
            NONCE_OID, bytes([0x30, 0x24, 0xA1, 0x22, 0x04, 0x20]) + nonce
        )
        credential = _certificate(
            "Test Credential",
            "Test Intermediate",
            credential_key.public_key(),
            self.intermediate_key,
            ca=False,
            extensions=[nonce_extension],
            days=credential_days,
        )
        attestation = cbor_dumps(
            {
                "fmt": "apple-appattest",
                "attStmt": {
                    "x5c": [
                        credential.public_bytes(serialization.Encoding.DER),
                        self.intermediate.public_bytes(serialization.Encoding.DER),
                    ],
                    "receipt": b"receipt",
                },
                "authData": auth_data,
            }
        )
        return attestation, real_key_id
