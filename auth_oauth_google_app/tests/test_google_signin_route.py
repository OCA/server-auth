# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest.mock import patch

from odoo.tests import JsonRpcException, tagged

from odoo.addons.auth_native_app_base.controllers.main import RATE_LIMITS
from odoo.addons.auth_native_app_base.tests.common import NativeAppHttpCase, open_signup

from .. import google_id_token
from . import token_fixtures as fx

ROUTE = "/auth_oauth_google_app/signin"


@tagged("post_install", "-at_install")
class TestGoogleSigninRoute(NativeAppHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].set_str(
            "auth_oauth_google_app.client_ids", f"web-client,{fx.AUDIENCE}"
        )
        cls.provider = cls.env.ref("auth_oauth.provider_google")

    def setUp(self):
        super().setUp()
        google_id_token._cache.update(keys={}, expires=0.0, fetched=0.0)
        patcher = patch.object(google_id_token, "_fetch_keys", fx.fetch_keys)
        patcher.start()
        self.addCleanup(patcher.stop)

    def signin(self, **claims):
        return self.make_jsonrpc_request(ROUTE, {"id_token": fx.make_token(**claims)})

    def signin_with_password(self, password, **claims):
        return self.make_jsonrpc_request(
            ROUTE, {"id_token": fx.make_token(**claims), "password": password}
        )

    def test_new_account(self):
        info = self.signin()
        user = self.env["res.users"].search([("login", "=", "anna@example.com")])
        self.assertEqual(info["uid"], user.id)
        self.assertEqual(self.session_uid(), user.id)
        self.assertEqual(user.name, "Anna Beispiel")
        self.assertEqual(user.oauth_provider_id, self.provider)
        self.assertEqual(user.oauth_uid, "1234567890")
        self.assertTrue(user._is_portal())

    def test_same_google_account_signs_in_again(self):
        first = self.signin()["uid"]
        self.make_jsonrpc_request("/web/session/destroy", {})
        # The Google account's email address changed: the link counts.
        self.assertEqual(self.signin(email="anna@new.example.com")["uid"], first)

    def test_links_portal_account_with_the_email(self):
        user = self.env["res.users"].create(
            {
                "name": "Anna",
                "login": "Anna@Example.com",
                "email": "Anna@Example.com",
                "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
            }
        )
        self.assertEqual(self.signin()["uid"], user.id)
        user.invalidate_recordset()
        self.assertEqual(user.oauth_uid, "1234567890")

    def _internal_user(self):
        return self.env["res.users"].create(
            {
                "name": "Anna",
                "login": "anna@example.com",
                "email": "anna@example.com",
                "password": "anna-password-1",
            }
        )

    def test_internal_account_needs_its_password(self):
        user = self._internal_user()
        with self.assertRaises(JsonRpcException) as error:
            self.signin()
        self.assertTrue(error.exception.args[0].endswith(".PasswordRequired"))
        self.assertFalse(user.oauth_uid)
        # Still a visitor: the route is for signed-in users only.
        with self.assertRaises(JsonRpcException):
            self.session_uid()

    def test_internal_account_wrong_password(self):
        user = self._internal_user()
        with self.assertRaises(JsonRpcException) as error:
            self.signin_with_password("wrong")
        self.assertEqual(error.exception.args[0], "odoo.exceptions.AccessDenied")
        self.assertFalse(user.oauth_uid)

    def test_internal_account_with_password(self):
        user = self._internal_user()
        self.assertEqual(self.signin_with_password("anna-password-1")["uid"], user.id)
        self.assertEqual(self.session_uid(), user.id)
        user.invalidate_recordset()
        self.assertEqual(user.oauth_uid, "1234567890")
        # Linked now, but the password is still needed.
        self.make_jsonrpc_request("/web/session/destroy", {})
        with self.assertRaises(JsonRpcException) as error:
            self.signin()
        self.assertTrue(error.exception.args[0].endswith(".PasswordRequired"))

    def test_unverified_email(self):
        with self.assertRaises(JsonRpcException):
            self.signin(email_verified=False)
        self.assertFalse(
            self.env["res.users"].search([("login", "=", "anna@example.com")])
        )

    def test_token_for_another_app(self):
        with self.assertRaises(JsonRpcException) as error:
            self.signin(aud="another-app")
        self.assertEqual(error.exception.args[0], "odoo.exceptions.AccessDenied")

    def test_signup_closed(self):
        open_signup(self.env, "b2b")
        with self.assertRaises(JsonRpcException):
            self.signin()

    def test_new_account_after_deleting_the_old_one(self):
        first = self.signin()["uid"]
        user = self.env["res.users"].browse(first)
        # As an account deletion does: the partner loses its email address, then
        # the user is deactivated.
        user.partner_id.sudo().email = False
        user.sudo()._deactivate_portal_user()
        # The deleted account's session is no longer valid: start as a visitor.
        self.opener.cookies.clear()
        second = self.signin()["uid"]
        self.assertNotEqual(second, first)
        self.assertEqual(self.env["res.users"].browse(second).oauth_uid, "1234567890")

    def test_rate_limit(self):
        limit, _window = RATE_LIMITS["signin"]
        for _index in range(limit):
            with self.assertRaises(JsonRpcException):
                self.signin(aud="another-app")
        with self.assertRaisesRegex(JsonRpcException, "RateLimitError"):
            self.signin()
