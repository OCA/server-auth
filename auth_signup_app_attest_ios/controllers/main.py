# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Account signup for a native iOS app.

The website's /web/signup form can be protected by a captcha, which a native app
can't solve. The app proves instead that the request comes from a genuine installation
of the app on a genuine Apple device (App Attest), bound to a one-time challenge and to
the account it signs up (see auth_native_app_base).
"""

import base64
import binascii
import logging

from odoo import http
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.tools import file_open

from odoo.addons.auth_native_app_base.controllers.main import (
    NativeAppController,
    client_data_hash,
    params,
    split_list,
)

from .. import app_attest

_logger = logging.getLogger(__name__)

PARAM_PREFIX = "auth_signup_app_attest_ios."
ROOT_CERTIFICATE_PATH = (
    "auth_signup_app_attest_ios/data/apple_app_attestation_root_ca.pem"
)


class IosAppSignup(NativeAppController):
    @http.route(
        "/auth_signup_app_attest_ios/signup",
        type="jsonrpc",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def ios_signup(self, challenge, key_id, attestation, name, login, password):
        """Creates the account like /web/signup, after checking the App Attest
        attestation of ``key_id`` for the challenge (from
        /auth_native_app_base/signup/challenge) and the account data.

        Returns what ``_app_signup_response`` returns: by default the session info
        of the new account, which is signed in."""
        self._check_signup_request(challenge)
        verified = self._verify_attestation(challenge, key_id, attestation, name, login)
        return self._attested_signup(
            verified.key_id,
            verified.public_key,
            f"ios_{verified.environment}",
            {"name": name, "login": login, "password": password, "platform": "ios"},
        )

    @http.route(
        "/.well-known/apple-app-site-association",
        type="http",
        auth="public",
        methods=["GET"],
        sitemap=False,
    )
    def apple_app_site_association(self):
        """Universal links: the configured paths of this site open the app where it
        is installed (iOS, iPadOS, macOS, visionOS)."""
        app_id = params().get_str(PARAM_PREFIX + "app_id")
        paths = split_list(params().get_str(PARAM_PREFIX + "app_link_paths"))
        details = (
            [{"appIDs": [app_id], "components": [{"/": path} for path in paths]}]
            if app_id and paths
            else []
        )
        return request.make_json_response({"applinks": {"details": details}})

    def _verify_attestation(self, challenge, key_id, attestation, name, login):
        app_id = params().get_str(PARAM_PREFIX + "app_id")
        if not app_id:
            raise UserError(
                request.env._("Creating an account in the app is not set up.")
            )
        try:
            key_id_bytes = base64.b64decode(key_id, validate=True)
            attestation_bytes = base64.b64decode(attestation, validate=True)
        except (binascii.Error, TypeError) as error:
            raise AccessDenied(request.env._("Invalid signup request.")) from error
        with file_open(ROOT_CERTIFICATE_PATH, "rb") as root_file:
            root_certificate = root_file.read()
        try:
            return app_attest.verify_attestation(
                attestation_bytes,
                key_id_bytes,
                client_data_hash(challenge, login, name),
                app_id,
                root_certificate,
                allow_development=params().get_bool(PARAM_PREFIX + "allow_development"),
            )
        except app_attest.AttestationError as error:
            _logger.info(
                "iOS signup rejected from %s: %s",
                request.httprequest.remote_addr,
                error,
            )
            raise AccessDenied(
                request.env._("This app could not be verified.")
            ) from error
