# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Builds Android Key Attestation certificate chains signed by a test certificate
authority, shaped like the Keystore's: root -> intermediate -> attested key with the
KeyDescription extension."""

import hashlib
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ..key_attestation import KEY_DESCRIPTION_OID

PACKAGE_NAME = "com.example.app"
SIGNING_CERTIFICATE = b"our signing certificate"
SIGNATURE_DIGEST = hashlib.sha256(SIGNING_CERTIFICATE).hexdigest()


# DER encoding, enough for a KeyDescription.


def _length(size):
    if size < 0x80:
        return bytes([size])
    raw = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def tlv(tag, content):
    return bytes([tag]) + _length(len(content)) + content


def sequence(*items):
    return tlv(0x30, b"".join(items))


def set_of(*items):
    return tlv(0x31, b"".join(items))


def integer(value, tag=0x02):
    return tlv(tag, value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big"))


def enumerated(value):
    return integer(value, 0x0A)


def octets(value):
    return tlv(0x04, value)


def boolean(value):
    return tlv(0x01, b"\xff" if value else b"\x00")


def explicit(number, content):
    """[number] EXPLICIT, context-specific and constructed, also for tags > 30."""
    if number < 31:
        return tlv(0xA0 | number, content)
    digits = []
    while True:
        digits.insert(0, number & 0x7F)
        number >>= 7
        if not number:
            break
    tag = bytes([0xBF]) + bytes([digit | 0x80 for digit in digits[:-1]] + [digits[-1]])
    return tag + _length(len(content)) + content


def key_description(
    challenge,
    security_level=1,
    package_name=PACKAGE_NAME,
    signing_certificate=SIGNING_CERTIFICATE,
    device_locked=True,
    boot_state=0,
):
    application_id = sequence(
        set_of(sequence(octets(package_name.encode()), integer(1))),
        set_of(octets(hashlib.sha256(signing_certificate).digest())),
    )
    root_of_trust = sequence(
        octets(b"\x01" * 32),
        boolean(device_locked),
        enumerated(boot_state),
        octets(b"\x02" * 32),
    )
    return sequence(
        integer(300),
        enumerated(security_level),
        integer(300),
        enumerated(security_level),
        octets(challenge),
        octets(b""),
        sequence(explicit(709, octets(application_id))),
        sequence(explicit(704, root_of_trust)),
    )


# Certificates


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
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    for extension in extensions:
        builder = builder.add_extension(extension, critical=False)
    return builder.sign(signing_key, hashes.SHA256())


def _der(certificate):
    return certificate.public_bytes(serialization.Encoding.DER)


class FakeGoogleAuthority:
    """A root and an intermediate CA that issue attestation certificates."""

    def __init__(self, intermediate_days=365):
        self.root_key = ec.generate_private_key(ec.SECP256R1())
        self.root = _certificate(
            "Test Key Attestation Root",
            "Test Key Attestation Root",
            self.root_key.public_key(),
            self.root_key,
            ca=True,
            days=3650,
        )
        self.intermediate_key = ec.generate_private_key(ec.SECP256R1())
        self.intermediate = _certificate(
            "Test Attestation Intermediate",
            "Test Key Attestation Root",
            self.intermediate_key.public_key(),
            self.root_key,
            ca=True,
            days=intermediate_days,
        )

    @property
    def root_public_keys(self):
        return {
            self.root.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        }

    def intermediate_der(self):
        return _der(self.intermediate)

    def chain(self, challenge, **description):
        """The DER certificates, leaf first, of a new key attested with
        ``challenge``. ``description`` changes the KeyDescription."""
        key = ec.generate_private_key(ec.SECP256R1())
        leaf = _certificate(
            "Android Keystore Key",
            "Test Attestation Intermediate",
            key.public_key(),
            self.intermediate_key,
            ca=False,
            extensions=[
                x509.UnrecognizedExtension(
                    KEY_DESCRIPTION_OID, key_description(challenge, **description)
                )
            ],
        )
        return [_der(leaf), _der(self.intermediate), _der(self.root)]
