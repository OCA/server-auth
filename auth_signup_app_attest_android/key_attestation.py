# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Verification of Android Key Attestation certificate chains.

Follows Google's "Verify hardware-backed key pairs with key attestation":
https://developer.android.com/privacy-and-security/security-key-attestation

The app creates a key in the Android Keystore with an attestation challenge; the
device's secure hardware (TEE or StrongBox) then issues a certificate chain for it, up
to a Google root. The leaf certificate carries the KeyDescription extension with the
challenge, the security level, the device's boot state and the package name and signing
certificates of the app that created the key.

Independent of Odoo, so it can be tested on its own.
"""

import base64
import hashlib
import itertools
import string
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization

KEY_DESCRIPTION_OID = x509.ObjectIdentifier("1.3.6.1.4.1.11129.2.1.17")

SECURITY_LEVELS = {0: "software", 1: "tee", 2: "strongbox"}
VERIFIED_BOOT_STATE_VERIFIED = 0

# AuthorizationList tags (context-specific, explicit).
TAG_ROOT_OF_TRUST = 704
TAG_ATTESTATION_APPLICATION_ID = 709


class AttestationError(Exception):
    """The chain is not a valid hardware key attestation for this app."""


@dataclass(frozen=True)
class VerifiedKey:
    # SHA-256 of the attested public key (SubjectPublicKeyInfo, DER).
    key_id: bytes
    # The attested public key, SubjectPublicKeyInfo (DER).
    public_key: bytes
    # "tee" or "strongbox"; "software" only for emulators (allow_emulator)
    security_level: str
    package_names: tuple
    device_locked: bool
    verified_boot: bool


def normalize_digest(digest):
    """A certificate digest as lowercase hex, from "AB:CD:…", "abcd…" or base64."""
    text = str(digest).strip().replace(":", "").replace(" ", "")
    if len(text) == 64 and all(char in string.hexdigits for char in text):
        return text.lower()
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), validate=False)
    except ValueError:
        return text.lower()
    return raw.hex() if len(raw) == 32 else text.lower()


def load_roots(pem_data):
    """The public keys (DER) of the trusted roots in a PEM bundle."""
    return {
        certificate.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        for certificate in x509.load_pem_x509_certificates(pem_data)
    }


def verify_chain(
    chain,
    client_data,
    package_name,
    signature_digests,
    root_public_keys,
    revoked_serials=frozenset(),
    require_verified_boot=True,
    allow_emulator=False,
    now=None,
):
    """Check a key attestation certificate chain from the Android Keystore.

    :param chain: the DER certificates, leaf first (KeyStore.getCertificateChain)
    :param client_data: the challenge the app passed to setAttestationChallenge
    :param package_name: the app's package name
    :param signature_digests: SHA-256 digests (hex) of the app's signing certificates;
        the attested app must be signed with one of them
    :param root_public_keys: public keys (DER) of Google's attestation roots
    :param revoked_serials: serial numbers (lowercase hex) Google has revoked
    :param require_verified_boot: reject devices with an unlocked bootloader or
        unverified system
    :param allow_emulator: for testing only: also accept chains that don't end in a
        Google root and keys that aren't hardware-backed, as the emulator's software
        keystore makes them. Such a chain proves nothing, anyone can forge it.
    :raises AttestationError: if any check fails
    :return: VerifiedKey
    """
    now = now or datetime.now(UTC)
    if len(chain) < 2:
        raise AttestationError("Certificate chain too short.")
    try:
        certificates = [x509.load_der_x509_certificate(der) for der in chain]
    except ValueError as error:
        raise AttestationError(f"Malformed certificate: {error}") from error

    # 1. Each certificate is signed by the next one, up to a Google root.
    _verify_signatures(certificates, root_public_keys, now, allow_emulator)

    # 2. Nothing in the chain is revoked (leaked device keys, compromised CAs).
    for certificate in certificates:
        if format(certificate.serial_number, "x") in revoked_serials:
            raise AttestationError("A certificate of the chain is revoked.")

    # 3. The leaf describes a hardware-backed key for our challenge.
    leaf = certificates[0]
    try:
        extension = leaf.extensions.get_extension_for_oid(KEY_DESCRIPTION_OID)
    except x509.ExtensionNotFound as error:
        raise AttestationError("Certificate without key description.") from error
    description = parse_key_description(extension.value.value)

    if description["challenge"] != client_data:
        raise AttestationError("Challenge does not match.")
    hardware_levels = (0, 1, 2) if allow_emulator else (1, 2)
    if description["attestation_security_level"] not in hardware_levels:
        raise AttestationError("The key is not hardware-backed.")
    if description["keymint_security_level"] not in hardware_levels:
        raise AttestationError("The key is not hardware-backed.")

    # 4. The device booted a verified system with a locked bootloader.
    root_of_trust = description["hardware"].get(TAG_ROOT_OF_TRUST)
    if root_of_trust is None and allow_emulator:
        root_of_trust = description["software"].get(TAG_ROOT_OF_TRUST)
    if root_of_trust is not None:
        device_locked, boot_state = _parse_root_of_trust(root_of_trust)
    elif allow_emulator:
        device_locked, boot_state = False, None
    else:
        raise AttestationError("Attestation without root of trust.")
    verified_boot = device_locked and boot_state == VERIFIED_BOOT_STATE_VERIFIED
    if require_verified_boot and not verified_boot and not allow_emulator:
        raise AttestationError("The device is unlocked or runs an unverified system.")

    # 5. The key was created by our app, signed with our certificate.
    package_names = _check_application(description, package_name, signature_digests)

    public_key = leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return VerifiedKey(
        key_id=hashlib.sha256(public_key).digest(),
        public_key=public_key,
        security_level=SECURITY_LEVELS[description["attestation_security_level"]],
        package_names=tuple(sorted(package_names)),
        device_locked=device_locked,
        verified_boot=verified_boot,
    )


def _verify_signatures(certificates, root_public_keys, now, allow_emulator=False):
    for certificate, issuer in itertools.pairwise(certificates):
        try:
            certificate.verify_directly_issued_by(issuer)
        except (ValueError, TypeError, InvalidSignature) as error:
            raise AttestationError(f"Certificate chain is broken: {error}") from error
    root_key = (
        certificates[-1]
        .public_key()
        .public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    if root_key not in root_public_keys and not allow_emulator:
        raise AttestationError("Chain does not end in a Google attestation root.")
    # The leaf's dates come from the device and are often meaningless; the CA ones
    # are not.
    for certificate in certificates[1:]:
        _check_validity(certificate, now)


def _check_application(description, package_name, signature_digests):
    """The package names of the attested app, if it is ours with our certificate."""
    application_id = description["software"].get(
        TAG_ATTESTATION_APPLICATION_ID
    ) or description["hardware"].get(TAG_ATTESTATION_APPLICATION_ID)
    if application_id is None:
        raise AttestationError("Attestation without application id.")
    package_names, digests = _parse_application_id(application_id)
    if package_name not in package_names:
        raise AttestationError("Attestation is for another app.")
    wanted = {normalize_digest(digest) for digest in signature_digests if digest}
    if not wanted & {digest.hex() for digest in digests}:
        raise AttestationError("The app is not signed with the expected certificate.")
    return package_names


def _check_validity(certificate, now):
    if not certificate.not_valid_before_utc <= now <= certificate.not_valid_after_utc:
        raise AttestationError(
            f"Certificate {certificate.subject.rfc4514_string()} expired."
        )


# KeyDescription ::= SEQUENCE {
#     attestationVersion INTEGER, attestationSecurityLevel ENUMERATED,
#     keyMintVersion INTEGER, keyMintSecurityLevel ENUMERATED,
#     attestationChallenge OCTET STRING, uniqueId OCTET STRING,
#     softwareEnforced AuthorizationList, hardwareEnforced AuthorizationList }


def parse_key_description(value):
    """The parts of the KeyDescription extension the checks need."""
    try:
        element, rest = der_read(value)
        if (element.tag_class, element.tag) != (UNIVERSAL, 0x10) or rest:
            raise ValueError("expected one sequence")
        fields = der_read_all(element.content)
        if len(fields) < 8:
            raise ValueError("too few fields")
        return {
            "attestation_version": _integer(fields[0]),
            "attestation_security_level": _integer(fields[1], ENUMERATED),
            "keymint_version": _integer(fields[2]),
            "keymint_security_level": _integer(fields[3], ENUMERATED),
            "challenge": _octets(fields[4]),
            "software": _authorization_list(fields[6]),
            "hardware": _authorization_list(fields[7]),
        }
    except (ValueError, IndexError) as error:
        raise AttestationError(f"Malformed key description: {error}") from error


def _authorization_list(element):
    """AuthorizationList: a SEQUENCE of explicitly tagged fields, as {tag: element}."""
    if (element.tag_class, element.tag) != (UNIVERSAL, 0x10):
        raise ValueError("expected an authorization list")
    entries = {}
    for entry in der_read_all(element.content):
        if entry.tag_class != CONTEXT:
            raise ValueError("unexpected field in authorization list")
        inner, _rest = der_read(entry.content)
        entries[entry.tag] = inner
    return entries


def _parse_root_of_trust(element):
    """RootOfTrust ::= SEQUENCE { verifiedBootKey OCTET STRING, deviceLocked BOOLEAN,
    verifiedBootState ENUMERATED, ... }"""
    try:
        fields = der_read_all(element.content)
        locked = fields[1]
        if (locked.tag_class, locked.tag) != (UNIVERSAL, 0x01):
            raise ValueError("expected a boolean")
        return locked.content != b"\x00", _integer(fields[2], ENUMERATED)
    except (ValueError, IndexError) as error:
        raise AttestationError(f"Malformed root of trust: {error}") from error


def _parse_application_id(element):
    """attestationApplicationId is an OCTET STRING holding
    AttestationApplicationId ::= SEQUENCE {
        package_infos SET OF SEQUENCE { package_name OCTET STRING, version INTEGER },
        signature_digests SET OF OCTET STRING }"""
    try:
        application_id, _rest = der_read(_octets(element))
        package_infos, signature_digests = der_read_all(application_id.content)[:2]
        package_names = {
            _octets(der_read_all(info.content)[0]).decode()
            for info in der_read_all(package_infos.content)
        }
        digests = {
            _octets(digest) for digest in der_read_all(signature_digests.content)
        }
        return package_names, digests
    except (ValueError, IndexError, UnicodeDecodeError) as error:
        raise AttestationError(f"Malformed application id: {error}") from error


# Minimal DER reader: enough for the KeyDescription, including the multi-byte tags of
# AuthorizationList fields (e.g. [704]).

UNIVERSAL = 0
CONTEXT = 2
ENUMERATED = 0x0A


@dataclass(frozen=True)
class Element:
    tag_class: int
    constructed: bool
    tag: int
    content: bytes


def der_read(data):
    """Reads one DER element: (Element, rest)."""
    first = data[0]
    tag_class, constructed, tag = first >> 6, bool(first & 0x20), first & 0x1F
    offset = 1
    if tag == 0x1F:
        tag = 0
        while True:
            byte = data[offset]
            offset += 1
            tag = (tag << 7) | (byte & 0x7F)
            if not byte & 0x80:
                break
    length = data[offset]
    offset += 1
    if length & 0x80:
        size = length & 0x7F
        if not 0 < size <= 4:
            raise ValueError("unsupported length")
        length = int.from_bytes(data[offset : offset + size], "big")
        offset += size
    if offset + length > len(data):
        raise ValueError("element longer than data")
    element = Element(tag_class, constructed, tag, data[offset : offset + length])
    return element, data[offset + length :]


def der_read_all(data):
    elements = []
    while data:
        element, data = der_read(data)
        elements.append(element)
    return elements


def _integer(element, tag=0x02):
    if (element.tag_class, element.tag) != (UNIVERSAL, tag) or not element.content:
        raise ValueError("expected an integer")
    return int.from_bytes(element.content, "big", signed=True)


def _octets(element):
    if (element.tag_class, element.tag) != (UNIVERSAL, 0x04):
        raise ValueError("expected an octet string")
    return element.content
