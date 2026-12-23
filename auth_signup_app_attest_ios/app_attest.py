# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Verification of Apple App Attest attestations.

Follows Apple's "Validating apps that connect to your server":
https://developer.apple.com/documentation/devicecheck/validating-apps-that-connect-to-your-server

Independent of Odoo, so it can be tested on its own.
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

# The certificate extension that carries the nonce (SHA-256 of authData and the client
# data hash), see Apple's documentation, step 4.
NONCE_OID = x509.ObjectIdentifier("1.2.840.113635.100.8.2")
AAGUID_PRODUCTION = b"appattest" + b"\x00" * 7
AAGUID_DEVELOPMENT = b"appattestdevelop"


class AttestationError(Exception):
    """The attestation is not a valid App Attest attestation for this app."""


@dataclass(frozen=True)
class VerifiedKey:
    key_id: bytes
    # The attested public key (uncompressed EC point), to verify later assertions.
    public_key: bytes
    environment: str
    receipt: bytes


def verify_attestation(
    attestation,
    key_id,
    client_data,
    app_id,
    root_certificate_pem,
    allow_development=False,
    now=None,
):
    """Check an attestation object from DCAppAttestService.attestKey.

    :param attestation: the attestation object (CBOR) as bytes
    :param key_id: the key identifier from DCAppAttestService.generateKey, as bytes
    :param client_data: the client data hash the app passed to attestKey
    :param app_id: "<team id>.<bundle id>"
    :param root_certificate_pem: Apple App Attestation Root CA
    :param allow_development: accept attestations of development builds
    :raises AttestationError: if any check fails
    :return: VerifiedKey
    """
    now = now or datetime.now(UTC)
    try:
        statement = cbor_loads(attestation)
    except (ValueError, IndexError) as error:
        raise AttestationError(f"Malformed attestation: {error}") from error
    if not isinstance(statement, dict) or statement.get("fmt") != "apple-appattest":
        raise AttestationError("Not an App Attest attestation.")
    att_stmt = statement.get("attStmt") or {}
    auth_data = statement.get("authData")
    certificates = att_stmt.get("x5c") or []
    if not isinstance(auth_data, bytes) or len(certificates) < 2:
        raise AttestationError(
            "Attestation without authenticator data or certificates."
        )

    # 1. The credential certificate chains up to Apple's root.
    try:
        credential_cert = x509.load_der_x509_certificate(certificates[0])
        intermediate_cert = x509.load_der_x509_certificate(certificates[1])
        root_cert = x509.load_pem_x509_certificate(root_certificate_pem)
    except ValueError as error:
        raise AttestationError(f"Malformed certificate: {error}") from error
    for certificate in (credential_cert, intermediate_cert, root_cert):
        _check_validity(certificate, now)
    _check_signed_by(credential_cert, intermediate_cert)
    _check_signed_by(intermediate_cert, root_cert)

    # 2.-4. The nonce in the certificate covers authData and the client data.
    nonce = hashlib.sha256(auth_data + client_data).digest()
    try:
        extension = credential_cert.extensions.get_extension_for_oid(NONCE_OID)
    except x509.ExtensionNotFound as error:
        raise AttestationError("Credential certificate without nonce.") from error
    if _nonce_from_extension(extension.value.value) != nonce:
        raise AttestationError("Nonce does not match.")

    # 5. The key identifier is the SHA-256 of the attested public key.
    public_key = credential_cert.public_key()
    if not isinstance(public_key, ec.EllipticCurvePublicKey):
        raise AttestationError("Credential key is not an EC key.")
    public_key_bytes = public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    if hashlib.sha256(public_key_bytes).digest() != key_id:
        raise AttestationError("Key identifier does not match the attested key.")

    environment = _check_auth_data(auth_data, app_id, key_id, allow_development)

    return VerifiedKey(
        key_id=key_id,
        public_key=public_key_bytes,
        environment=environment,
        receipt=att_stmt.get("receipt") or b"",
    )


def _check_auth_data(auth_data, app_id, key_id, allow_development):
    """Steps 6.-9.: authData is for this app, a new key, the expected environment
    and the attested key. Returns the environment."""
    if len(auth_data) < 55:
        raise AttestationError("Authenticator data too short.")
    if auth_data[:32] != hashlib.sha256(app_id.encode()).digest():
        raise AttestationError("Attestation is for another app.")
    if int.from_bytes(auth_data[33:37], "big") != 0:
        raise AttestationError("Counter of a new key must be 0.")
    aaguid = auth_data[37:53]
    if aaguid == AAGUID_PRODUCTION:
        environment = "production"
    elif aaguid == AAGUID_DEVELOPMENT:
        if not allow_development:
            raise AttestationError(
                "Attestations of development builds are not accepted."
            )
        environment = "development"
    else:
        raise AttestationError("Unknown App Attest environment.")
    credential_id_length = int.from_bytes(auth_data[53:55], "big")
    if auth_data[55 : 55 + credential_id_length] != key_id:
        raise AttestationError("Credential id does not match the key identifier.")
    return environment


def _check_validity(certificate, now):
    not_before = getattr(certificate, "not_valid_before_utc", None) or (
        certificate.not_valid_before.replace(tzinfo=UTC)
    )
    not_after = getattr(certificate, "not_valid_after_utc", None) or (
        certificate.not_valid_after.replace(tzinfo=UTC)
    )
    if not not_before <= now <= not_after:
        raise AttestationError(
            f"Certificate {certificate.subject.rfc4514_string()} expired."
        )


def _check_signed_by(certificate, issuer):
    if certificate.issuer != issuer.subject:
        raise AttestationError("Certificate chain is broken.")
    try:
        constraints = issuer.extensions.get_extension_for_class(x509.BasicConstraints)
    except x509.ExtensionNotFound as error:
        raise AttestationError("Issuer is not a certificate authority.") from error
    if not constraints.value.ca:
        raise AttestationError("Issuer is not a certificate authority.")
    issuer_key = issuer.public_key()
    if not isinstance(issuer_key, ec.EllipticCurvePublicKey):
        raise AttestationError("Unexpected issuer key type.")
    try:
        issuer_key.verify(
            certificate.signature,
            certificate.tbs_certificate_bytes,
            ec.ECDSA(certificate.signature_hash_algorithm),
        )
    except InvalidSignature as error:
        raise AttestationError("Certificate signature is invalid.") from error


def _nonce_from_extension(value):
    """The nonce in the extension: SEQUENCE { [1] EXPLICIT OCTET STRING nonce }."""
    try:
        tag, sequence, _rest = _der_read(value)
        if tag != 0x30:
            raise ValueError("expected a sequence")
        tag, tagged, _rest = _der_read(sequence)
        if tag != 0xA1:
            raise ValueError("expected [1]")
        tag, nonce, _rest = _der_read(tagged)
        if tag != 0x04:
            raise ValueError("expected an octet string")
    except (ValueError, IndexError) as error:
        raise AttestationError(f"Malformed nonce extension: {error}") from error
    return nonce


def _der_read(data):
    """Reads one DER element: (tag, content, rest)."""
    tag = data[0]
    length = data[1]
    offset = 2
    if length & 0x80:
        size = length & 0x7F
        if not 0 < size <= 4:
            raise ValueError("unsupported length")
        length = int.from_bytes(data[2 : 2 + size], "big")
        offset += size
    if offset + length > len(data):
        raise ValueError("element longer than data")
    return tag, data[offset : offset + length], data[offset + length :]


# Minimal CBOR (RFC 8949) decoder for attestation objects: maps, arrays, byte and text
# strings and integers, definite lengths only.


def cbor_loads(data):
    value, offset = _cbor_read(data, 0)
    if offset != len(data):
        raise ValueError("trailing data")
    return value


def _cbor_read(data, offset):
    initial = data[offset]
    major, info = initial >> 5, initial & 0x1F
    offset += 1
    if info < 24:
        argument = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if offset + size > len(data):
            raise ValueError("truncated")
        argument = int.from_bytes(data[offset : offset + size], "big")
        offset += size
    else:
        raise ValueError("indefinite lengths are not supported")

    if major == 0:
        return argument, offset
    if major == 1:
        return -1 - argument, offset
    if major in (2, 3):
        if offset + argument > len(data):
            raise ValueError("truncated string")
        raw = data[offset : offset + argument]
        return (raw if major == 2 else raw.decode()), offset + argument
    if major == 4:
        items = []
        for _index in range(argument):
            item, offset = _cbor_read(data, offset)
            items.append(item)
        return items, offset
    if major == 5:
        mapping = {}
        for _index in range(argument):
            key, offset = _cbor_read(data, offset)
            value, offset = _cbor_read(data, offset)
            mapping[key] = value
        return mapping, offset
    raise ValueError(f"unsupported major type {major}")
