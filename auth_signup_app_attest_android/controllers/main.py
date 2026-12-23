# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Account signup for the Android app.

The counterpart of the iOS signup (``auth_signup_app_attest_ios``): instead of Apple
App Attest, the app creates a key in the Android Keystore with an attestation
challenge and sends the key's certificate chain. The device's secure hardware signs
that chain up to a Google root; it names the app (package name and signing
certificate), the device's boot state and the challenge. See ``key_attestation.py``.

The module also adds the app to ``/.well-known/assetlinks.json`` (served by
``auth_passkey``), so links of this site open the app (Android App Links).
"""

import base64
import binascii
import logging
import threading
import time

import requests

from odoo import http
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.tools import file_open

from odoo.addons.auth_native_app_base.controllers.main import (
    NativeAppController,
    client_data_hash,
)
from odoo.addons.auth_passkey.controllers.main import WebauthnController
from odoo.addons.auth_passkey.mobile_utils import _WEB_WELL_KNOW_ANDROID

from .. import key_attestation

_logger = logging.getLogger(__name__)

PARAM_PREFIX = "auth_signup_app_attest_android."
ROOTS_PATH = "auth_signup_app_attest_android/data/google_hardware_attestation_roots.pem"
# Certificates Google has revoked or suspended (leaked device keys, broken firmware).
STATUS_URL = "https://android.googleapis.com/attestation/status"
STATUS_LIFETIME = 24 * 3600
# After a failed download, wait this long before trying again.
STATUS_RETRY = 10 * 60
STATUS_TIMEOUT = 5
MAX_CHAIN_LENGTH = 10

_status_lock = threading.Lock()
_status = {"serials": frozenset(), "valid_until": 0.0}


def revoked_serials():
    """The serial numbers (lowercase hex) of revoked certificates, downloaded once a
    day per server process. If Google can't be reached, the last list is used (or none):
    the signature chain is still checked, and a signup is not worth an outage."""
    with _status_lock:
        if time.time() < _status["valid_until"]:
            return _status["serials"]
        try:
            response = requests.get(STATUS_URL, timeout=STATUS_TIMEOUT)
            response.raise_for_status()
            entries = response.json()["entries"]
            _status["serials"] = frozenset(
                str(serial).lower().lstrip("0") or "0" for serial in entries
            )
            _status["valid_until"] = time.time() + STATUS_LIFETIME
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            _logger.warning("Could not load the attestation revocation list: %s", error)
            _status["valid_until"] = time.time() + STATUS_RETRY
        return _status["serials"]


def _settings(env):
    params = env["ir.config_parameter"].sudo()
    return {
        "package_name": params.get_str(PARAM_PREFIX + "package_name"),
        "signature_digests": _digests(
            params.get_str(PARAM_PREFIX + "signature_digests")
        ),
        "require_verified_boot": params.get_bool(
            PARAM_PREFIX + "require_verified_boot"
        ),
        "allow_emulator": params.get_bool(PARAM_PREFIX + "allow_emulator"),
    }


def _digests(text):
    """The valid SHA-256 digests (lowercase hex) of a comma separated list; anything
    else is ignored with a warning."""
    digests = []
    for item in (text or "").replace(";", ",").split(","):
        if not item.strip():
            continue
        digest = key_attestation.normalize_digest(item)
        if len(digest) == 64 and all(char in "0123456789abcdef" for char in digest):
            digests.append(digest)
        else:
            _logger.warning("Ignoring invalid signing certificate digest %r", item)
    return digests


def _fingerprint(digest):
    """ "ab12…" -> "AB:12:…", the format of assetlinks.json."""
    return ":".join(digest[index : index + 2] for index in range(0, 64, 2)).upper()


class AndroidAppSignup(NativeAppController):
    def _android_settings(self):
        settings = _settings(request.env)
        if not (settings["package_name"] and settings["signature_digests"]):
            raise UserError(
                request.env._("Creating an account in the app is not set up.")
            )
        return settings

    @http.route(
        "/auth_signup_app_attest_android/challenge",
        type="jsonrpc",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def android_signup_challenge(self):
        """Like /auth_native_app_base/signup/challenge, but fails right away if the
        Android signup is not set up, so the app can offer the website instead before
        the form is filled in."""
        self._android_settings()
        return self.signup_challenge()

    @http.route(
        "/auth_signup_app_attest_android/signup",
        type="jsonrpc",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def android_signup(self, challenge, certificate_chain, name, login, password):
        """Creates the account like /web/signup, after checking the key attestation.

        :param certificate_chain: the attested key's certificates (DER, base64), leaf
            first, as KeyStore.getCertificateChain returns them; the key was created
            with ``SHA-256("<challenge>\\n<login>\\n<name>")`` as attestation challenge

        Returns what ``_app_signup_response`` returns: by default the session info
        of the new account, which is signed in."""
        settings = self._android_settings()
        self._check_signup_request(challenge)
        verified = self._verify_key_attestation(
            settings, challenge, certificate_chain, name, login
        )
        if verified.security_level == "software" or not verified.verified_boot:
            _logger.warning(
                "Android signup without hardware attestation accepted "
                "(allow_emulator is on) for %s",
                login,
            )
        return self._attested_signup(
            verified.key_id,
            verified.public_key,
            f"android_{verified.security_level}",
            {"name": name, "login": login, "password": password, "platform": "android"},
        )

    def _verify_key_attestation(self, settings, challenge, chain, name, login):
        if not isinstance(chain, list) or not 2 <= len(chain) <= MAX_CHAIN_LENGTH:
            raise AccessDenied(request.env._("Invalid signup request."))
        try:
            certificates = [base64.b64decode(item, validate=True) for item in chain]
        except (binascii.Error, TypeError, ValueError) as error:
            raise AccessDenied(request.env._("Invalid signup request.")) from error
        with file_open(ROOTS_PATH, "rb") as roots_file:
            roots = key_attestation.load_roots(roots_file.read())
        try:
            return key_attestation.verify_chain(
                certificates,
                client_data_hash(challenge, login, name),
                settings["package_name"],
                settings["signature_digests"],
                roots,
                revoked_serials=revoked_serials(),
                require_verified_boot=settings["require_verified_boot"],
                allow_emulator=settings["allow_emulator"],
            )
        except key_attestation.AttestationError as error:
            _logger.info(
                "Android signup rejected from %s: %s",
                request.httprequest.remote_addr,
                error,
            )
            raise AccessDenied(
                request.env._("This app could not be verified.")
            ) from error


class AssetLinks(WebauthnController):
    @http.route()
    def web_well_known_android(self):
        """Odoo's own apps (passkeys), plus the configured app once its signing
        certificates are set: then Android opens the links of this site in the app
        without asking (App Links)."""
        statements = list(_WEB_WELL_KNOW_ANDROID)
        settings = _settings(request.env)
        if settings["package_name"] and settings["signature_digests"]:
            statements.append(
                {
                    "relation": [
                        "delegate_permission/common.handle_all_urls",
                        "delegate_permission/common.get_login_creds",
                    ],
                    "target": {
                        "namespace": "android_app",
                        "package_name": settings["package_name"],
                        "sha256_cert_fingerprints": [
                            _fingerprint(digest)
                            for digest in settings["signature_digests"]
                        ],
                    },
                }
            )
        return request.make_json_response(
            statements, {"Content-Type": "application/json"}
        )
