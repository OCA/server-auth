# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import time
from unittest.mock import patch

from odoo.tests import JsonRpcException, tagged

from odoo.addons.auth_native_app_base.controllers import main as native_app
from odoo.addons.auth_native_app_base.tests.common import NativeAppHttpCase, open_signup

from ..app_attest import VerifiedKey
from ..controllers import main as app_signup

APP_ID = "TEAMID1234.com.example.App"
ROUTE = "/auth_signup_app_attest_ios/signup"


@tagged("post_install", "-at_install")
class TestIosSignupRoute(NativeAppHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].set_str(
            app_signup.PARAM_PREFIX + "app_id", APP_ID
        )

    def setUp(self):
        super().setUp()
        self.key_id = b"\x07" * 32

    def challenge(self):
        return self.make_jsonrpc_request("/auth_native_app_base/signup/challenge")[
            "challenge"
        ]

    def signup(self, challenge, login="ann@example.com", key_id=None):
        return self.make_jsonrpc_request(
            ROUTE,
            {
                "challenge": challenge,
                "key_id": base64.b64encode(key_id or self.key_id).decode(),
                "attestation": base64.b64encode(b"attestation").decode(),
                "name": "Ann",
                "login": login,
                "password": "a long and good password",
            },
        )

    def verified(self, *args, **kwargs):
        return VerifiedKey(
            key_id=self.key_id,
            public_key=b"\x04" + b"\x01" * 64,
            environment="development",
            receipt=b"",
        )

    def patch_verify(self, **kwargs):
        kwargs.setdefault("side_effect", self.verified)
        return patch.object(app_signup.app_attest, "verify_attestation", **kwargs)

    def test_apple_app_site_association(self):
        url = "/.well-known/apple-app-site-association"
        self.assertEqual(self.url_open(url).json(), {"applinks": {"details": []}})
        self.env["ir.config_parameter"].set_str(
            app_signup.PARAM_PREFIX + "app_link_paths", "/web/reset_password, /shop"
        )
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        details = response.json()["applinks"]["details"]
        self.assertEqual(details[0]["appIDs"], [APP_ID])
        paths = [component["/"] for component in details[0]["components"]]
        self.assertEqual(paths, ["/web/reset_password", "/shop"])

    def test_signup_creates_and_signs_in_account(self):
        with self.patch_verify() as verify:
            info = self.signup(self.challenge())
        user = self.find_user()
        self.assertTrue(user)
        self.assertEqual(info["uid"], user.id)
        # A portal user, marked as created in the iOS app.
        self.assertTrue(user._is_portal())
        self.assertEqual(user.app_signup_platform, "ios")
        # The attestation was checked for this app and this account.
        _attestation, key_id, _client_data, app_id, _root = verify.call_args.args
        self.assertEqual(key_id, self.key_id)
        self.assertEqual(app_id, APP_ID)
        key = self.env["auth.app.attest.key"].search([("user_id", "=", user.id)])
        self.assertEqual(key.environment, "ios_development")
        # The session belongs to the new account.
        session = self.make_jsonrpc_request("/web/session/get_session_info")
        self.assertEqual(session["uid"], user.id)

    def test_client_data_covers_challenge_and_account(self):
        challenge = self.challenge()
        with self.patch_verify() as verify:
            self.signup(challenge)
        self.assertEqual(
            verify.call_args.args[2],
            native_app.client_data_hash(challenge, "ann@example.com", "Ann"),
        )

    def test_not_set_up(self):
        self.env["ir.config_parameter"].set_str(app_signup.PARAM_PREFIX + "app_id", "")
        with self.patch_verify(), self.assertRaisesRegex(JsonRpcException, "UserError"):
            self.signup(self.challenge())
        self.assertFalse(self.find_user())

    def test_failed_attestation_creates_nothing(self):
        with (
            self.patch_verify(
                side_effect=app_signup.app_attest.AttestationError("bad")
            ),
            self.assertRaises(JsonRpcException),
        ):
            self.signup(self.challenge())
        self.assertFalse(self.find_user())

    def test_bad_base64_is_rejected(self):
        with self.patch_verify(), self.assertRaises(JsonRpcException):
            self.make_jsonrpc_request(
                ROUTE,
                {
                    "challenge": self.challenge(),
                    "key_id": "not base64!",
                    "attestation": "",
                    "name": "Ann",
                    "login": "ann@example.com",
                    "password": "a long and good password",
                },
            )
        self.assertFalse(self.find_user())

    def test_key_can_sign_up_only_once(self):
        with self.patch_verify():
            self.signup(self.challenge())
            self.make_jsonrpc_request("/web/session/destroy")
            with self.assertRaises(JsonRpcException):
                self.signup(self.challenge(), login="eve@example.com")
        self.assertFalse(self.find_user("eve@example.com"))

    def test_existing_email_is_rejected(self):
        self.env["res.users"].create(
            {"name": "Ann", "login": "ann@example.com", "email": "ann@example.com"}
        )
        with self.patch_verify(), self.assertRaises(JsonRpcException):
            self.signup(self.challenge())
        self.assertFalse(self.env["auth.app.attest.key"].search([]))

    def test_invalid_email_is_rejected(self):
        with self.patch_verify(), self.assertRaises(JsonRpcException):
            self.signup(self.challenge(), login="not an email")
        self.assertFalse(self.find_user("not an email"))

    def test_forged_and_expired_challenges_are_rejected(self):
        with self.patch_verify():
            for forged in ("123.abc.forged", "no-dots", "x.y.z"):
                with self.assertRaises(JsonRpcException):
                    self.signup(forged)
            challenge = self.challenge()
            with (
                patch.object(
                    native_app,
                    "now",
                    return_value=time.time() + native_app.CHALLENGE_LIFETIME + 60,
                ),
                self.assertRaises(JsonRpcException),
            ):
                self.signup(challenge)
        self.assertFalse(self.find_user())

    def test_closed_signup_is_rejected(self):
        challenge = self.challenge()
        open_signup(self.env, "b2b")
        with self.patch_verify(), self.assertRaisesRegex(JsonRpcException, "UserError"):
            self.signup(challenge)
        self.assertFalse(self.find_user())

    def test_signup_rate_limit(self):
        limit, _window = native_app.RATE_LIMITS["signup"]
        with self.patch_verify():
            for index in range(limit):
                # Rejected (forged challenge), but counted.
                with self.assertRaisesRegex(JsonRpcException, "AccessDenied"):
                    self.signup(f"{index}.forged.challenge")
            with self.assertRaisesRegex(JsonRpcException, "RateLimitError"):
                self.signup(self.challenge())
        self.assertFalse(self.find_user())
