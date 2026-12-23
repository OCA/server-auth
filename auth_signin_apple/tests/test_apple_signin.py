# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from odoo.tests import JsonRpcException, tagged

from odoo.addons.auth_native_app_base.tests.common import NativeAppHttpCase, open_signup

from .. import apple_id
from ..controllers import main
from . import token_fixtures as fx

APP_ROUTE = "/auth_signin_apple/app/signin"
NONCE = "random-nonce-of-the-app"


@tagged("post_install", "-at_install")
class TestAppleSignin(NativeAppHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"]
        params.set_str("auth_signin_apple.app_client_ids", fx.APP_ID)
        params.set_str("auth_signin_apple.services_id", fx.SERVICES_ID)
        params.set_str("auth_signin_apple.team_id", "TEAM")
        params.set_str("auth_signin_apple.key_id", "KEY")
        params.set_str("auth_signin_apple.private_key", fx.SIGNIN_KEY_PEM)

    def setUp(self):
        super().setUp()
        apple_id._cache.update(keys={}, expires=0.0, fetched=0.0)
        self.exchanged = []
        self.revoked = []
        for target, name, replacement in [
            (apple_id, "_fetch_keys", fx.fetch_keys),
            (
                apple_id,
                "exchange_code",
                lambda code, client_id, secret, redirect_uri=None: (
                    self.exchanged.append((code, client_id, redirect_uri))
                    or {"refresh_token": f"refresh-{code}"}
                ),
            ),
            (
                apple_id,
                "revoke",
                lambda token, client_id, secret: self.revoked.append(
                    (token, client_id)
                ),
            ),
        ]:
            patcher = patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def app_signin(self, nonce=NONCE, **claims):
        claims.setdefault("nonce", apple_id.nonce_hash(NONCE))
        return self.make_jsonrpc_request(
            APP_ROUTE,
            {
                "identity_token": fx.make_token(**claims),
                "nonce": nonce,
                "authorization_code": "code-1",
                "given_name": "Anna",
                "family_name": "Beispiel",
            },
        )

    def find_user(self, login="anna@example.com"):
        return self.env["res.users"].search([("login", "=", login)])

    # -- App ---------------------------------------------------------------------

    def test_app_new_account(self):
        info = self.app_signin()
        user = self.find_user()
        self.assertEqual(info["uid"], user.id)
        self.assertEqual(self.session_uid(), user.id)
        self.assertEqual(user.name, "Anna Beispiel")
        self.assertEqual(user.apple_uid, "001234.abcdef.1234")
        self.assertTrue(user._is_portal())
        self.assertEqual(user.app_signup_platform, "ios")
        self.assertEqual(self.exchanged, [("code-1", fx.APP_ID, None)])
        self.assertEqual(user.sudo().apple_refresh_token, "refresh-code-1")

    def test_app_same_apple_id_signs_in_again(self):
        first = self.app_signin()["uid"]
        self.make_jsonrpc_request("/web/session/destroy", {})
        # Later sign-ins may come without the email address: the link counts.
        self.assertEqual(self.app_signin(email=None)["uid"], first)
        # The refresh token is fetched once.
        self.assertEqual(len(self.exchanged), 1)

    def test_app_links_portal_account_with_the_email(self):
        user = self.env["res.users"].create(
            {
                "name": "Anna",
                "login": "Anna@Example.com",
                "email": "Anna@Example.com",
                "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
            }
        )
        self.assertEqual(self.app_signin()["uid"], user.id)
        user.invalidate_recordset()
        self.assertEqual(user.apple_uid, "001234.abcdef.1234")

    def test_app_internal_account_is_not_linked(self):
        self.env["res.users"].create(
            {"name": "Anna", "login": "anna@example.com", "email": "anna@example.com"}
        )
        with self.assertRaises(JsonRpcException) as error:
            self.app_signin()
        self.assertEqual(error.exception.args[0], "odoo.exceptions.AccessDenied")
        with self.assertRaises(JsonRpcException):
            self.session_uid()

    def test_app_wrong_nonce(self):
        with self.assertRaises(JsonRpcException) as error:
            self.app_signin(nonce="replayed")
        self.assertEqual(error.exception.args[0], "odoo.exceptions.AccessDenied")
        self.assertFalse(self.find_user())

    def test_app_token_of_the_website(self):
        with self.assertRaises(JsonRpcException):
            self.app_signin(aud=fx.SERVICES_ID)

    def test_app_unverified_email(self):
        with self.assertRaises(JsonRpcException):
            self.app_signin(email_verified="false")
        self.assertFalse(self.find_user())

    def test_app_signup_closed(self):
        open_signup(self.env, "b2b")
        with self.assertRaises(JsonRpcException):
            self.app_signin()

    def test_account_deletion_revokes(self):
        self.app_signin()
        user = self.find_user()
        user.sudo()._deactivate_portal_user()  # as the deletion routes do
        self.assertEqual(self.revoked, [("refresh-code-1", fx.APP_ID)])
        user = user.sudo().with_context(active_test=False)
        self.assertFalse(user.apple_uid)
        self.assertFalse(user.apple_refresh_token)

    # -- Website -----------------------------------------------------------------

    def test_login_page_shows_apple(self):
        response = self.url_open("/web/login")
        self.assertIn("/auth_signin_apple/authorize", response.text)
        self.env["ir.config_parameter"].set_str("auth_signin_apple.services_id", "")
        self.assertNotIn(
            "/auth_signin_apple/authorize", self.url_open("/web/login").text
        )

    def test_web_authorize(self):
        response = self.url_open(
            "/auth_signin_apple/authorize?redirect=/my/home", allow_redirects=False
        )
        location = urlparse(response.headers["Location"])
        self.assertEqual(location.netloc, "appleid.apple.com")
        query = parse_qs(location.query)
        self.assertEqual(query["client_id"], [fx.SERVICES_ID])
        self.assertEqual(query["response_mode"], ["form_post"])
        cookie = response.headers["Set-Cookie"]
        self.assertIn("SameSite=None", cookie)
        self.assertIn("Secure", cookie)

    def web_signin(self, state="state-1", cookie_state="state-1", redirect="/my/home"):
        value = json.dumps({"s": cookie_state, "r": redirect})
        self.opener.cookies.set(
            main.STATE_COOKIE,
            base64.urlsafe_b64encode(value.encode()).decode(),
            path=main.STATE_COOKIE_PATH,
        )
        token = fx.make_token(aud=fx.SERVICES_ID, nonce=self.web_nonce(state))
        return self.url_open(
            "/auth_signin_apple/signin",
            data={
                "state": state,
                "id_token": token,
                "code": "web-code",
                "user": json.dumps({"name": {"firstName": "Anna", "lastName": "Web"}}),
            },
            allow_redirects=False,
        )

    def web_nonce(self, state):
        """The nonce the website asks Apple for, for a state."""
        return main.hmac(self.env(su=True), main.NONCE_SCOPE, state)

    def test_web_signin(self):
        response = self.web_signin()
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/my/home"))
        user = self.find_user()
        self.assertEqual(user.name, "Anna Web")
        self.assertFalse(user.app_signup_platform)
        self.assertEqual(self.session_uid(), user.id)
        self.assertEqual(
            self.exchanged,
            [
                (
                    "web-code",
                    fx.SERVICES_ID,
                    f"{self.base_url()}/auth_signin_apple/signin",
                )
            ],
        )

    def test_web_signin_wrong_state(self):
        response = self.web_signin(cookie_state="another-state")
        self.assertTrue(response.headers["Location"].endswith("/web/login"))
        self.assertFalse(self.find_user())

    def test_web_signin_no_open_redirect(self):
        response = self.web_signin(redirect="//evil.example/")
        self.assertNotIn("evil.example", response.headers["Location"])
