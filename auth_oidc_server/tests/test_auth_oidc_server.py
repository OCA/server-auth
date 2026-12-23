# Copyright 2026 Vortex Dimensión Digital
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import json
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from freezegun import freeze_time

from odoo.exceptions import AccessError, ValidationError
from odoo.http import request
from odoo.modules import neutralize
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import hash_sign

APP = "my app"
URI = "https://app.example.com/callback"
OTHER_URI = "https://app.example.com/other"
# PKCE: the app asks for the code with a hash (the challenge), and must show the
# original text (the verifier) to use it. Example of RFC 7636, appendix B.
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
PKCE = {
    "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    "code_challenge_method": "S256",
}


def b64decode(data):
    # Tokens and keys leave out the "=" at the end, but Python needs it
    return base64.urlsafe_b64decode(data + "==")


@tagged("post_install", "-at_install")
class TestAuthOidcServer(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, "Ana@Example.com", name="Ana", email="boss@example.com"
        )
        cls.app = cls.env["oidc.server.client"].create(
            {"identifier": APP, "redirect_uris": f"{URI}\n\n{OTHER_URI}"}
        )
        cls.secret = cls.app.action_generate_secret()["params"]["message"]

    def setUp(self):
        super().setUp()
        self.authenticate(self.user.login, self.user.login)

    def authorize(self, **params):
        """Open the link that the app shows to log in with Odoo."""
        params = {
            "client_id": APP,
            "redirect_uri": URI,
            "response_type": "code",
            "scope": "openid",
            "state": "a&b",  # The app must get it back, encoded as a%26b
            **params,
        }
        return self.url_open("/oidc/authorize", params=params, allow_redirects=False)

    def get_code(self, **params):
        """Log in to the app and return the code that it gets."""
        location = self.authorize(**params).headers["Location"]
        code = parse_qs(urlsplit(location).query)["code"][0]
        self.assertEqual(location, f"{URI}?code={code}&state=a%26b")
        return code

    def exchange(self, code, **data):
        """Exchange the code for tokens, as the server of the app does."""
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": URI,
            "client_id": APP,
            "client_secret": self.secret,
            **data,
        }
        return self.url_open("/oidc/token", data)

    def userinfo(self, token):
        headers = {"Authorization": f"Bearer {token}"}
        return self.url_open("/oidc/userinfo", headers=headers)

    def assert_error(self, response, status, error):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json(), {"error": error})

    def test_full_flow(self):
        code = self.get_code(nonce="n1", **PKCE)
        response = self.exchange(code, code_verifier=VERIFIER)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        tokens = response.json()

        # The app checks the ID token with the key that Odoo publishes
        config = self.url_open("/.well-known/openid-configuration").json()
        self.assertEqual(config["issuer"], self.base_url())
        key = self.url_open(config["jwks_uri"]).json()["keys"][0]
        e = int.from_bytes(b64decode(key["e"]), "big")
        n = int.from_bytes(b64decode(key["n"]), "big")
        header, claims, signature = tokens["id_token"].split(".")
        signed = f"{header}.{claims}".encode()
        # Raises InvalidSignature if it was signed with another key
        rsa.RSAPublicNumbers(e, n).public_key().verify(
            b64decode(signature), signed, padding.PKCS1v15(), hashes.SHA256()
        )
        header = json.loads(b64decode(header))
        self.assertEqual(header["alg"], "RS256")
        self.assertEqual(header["kid"], key["kid"])

        # The email is the login: users can write any address in their email field
        sub = f"odoo-{self.user.id}"
        user = {"sub": sub, "name": "Ana", "email": "ana@example.com"}
        self.assertEqual(self.userinfo(tokens["access_token"]).json(), user)
        claims = json.loads(b64decode(claims))
        self.assertEqual(claims.pop("exp") - claims.pop("iat"), 3600)
        expected = {**user, "iss": self.base_url(), "aud": APP, "nonce": "n1"}
        self.assertEqual(claims, expected)

    def test_login_is_not_an_email(self):
        token = self.exchange(self.get_code()).json()["access_token"]
        self.user.login = "ana"
        self.assertNotIn("email", self.userinfo(token).json())

    def test_not_logged_in(self):
        self.logout()
        # The scope is wrong, but nobody is sent to the app before logging in.
        # The login page then returns to the same link.
        location = self.authorize(scope="email").headers["Location"]
        self.assertIn("/web/login?redirect=%2Foidc%2Fauthorize%3F", location)

    def test_prompt_none(self):
        """The app asks for an answer without showing any page to the user."""
        self.get_code(prompt="none")
        self.logout()
        location = self.authorize(prompt="none").headers["Location"]
        self.assertEqual(location, f"{URI}?error=login_required&state=a%26b")

    def test_session_ended_without_error(self):
        """Some modules, as auth_session_timeout, log out here but don't raise."""

        def _authenticate(*args):
            request.session.logout(keep_db=True)

        with patch.object(self.registry["ir.http"], "_authenticate", _authenticate):
            location = self.authorize().headers["Location"]
        self.assertIn("/web/login?", location)

    def test_portal_user(self):
        portal = new_test_user(self.env, "portal@example.com", "base.group_portal")
        self.authenticate(portal.login, portal.login)
        location = self.authorize().headers["Location"]
        self.assertEqual(location, f"{URI}?error=access_denied&state=a%26b")

    def test_archived_user(self):
        """Archiving a user also stops the codes and tokens they already have."""
        code = self.get_code()
        token = self.exchange(self.get_code()).json()["access_token"]
        self.user.active = False
        self.assert_error(self.exchange(code), 400, "invalid_grant")
        self.assert_error(self.userinfo(token), 401, "invalid_token")

    def test_authorize_errors(self):
        for params, error in (
            ({"response_type": "token"}, "unsupported_response_type"),
            ({"scope": "email"}, "invalid_scope"),
            ({**PKCE, "code_challenge_method": "plain"}, "invalid_request"),
            ({**PKCE, "code_challenge": "short"}, "invalid_request"),
            ({"code_challenge_method": "S256"}, "invalid_request"),
            ({"request": "x"}, "request_not_supported"),
            ({"request_uri": "https://x"}, "request_uri_not_supported"),
            # There are no pages for these
            ({"prompt": "login"}, "interaction_required"),
            ({"prompt": "none consent"}, "interaction_required"),
            ({"max_age": "0"}, "interaction_required"),
        ):
            with self.subTest(params):
                location = self.authorize(**params).headers["Location"]
                self.assertEqual(location, f"{URI}?error={error}&state=a%26b")

    def test_open_redirect(self):
        """Users, and their codes, are only sent to the exact addresses registered."""
        for params in (
            {"client_id": "unknown"},
            {"redirect_uri": "https://evil.example.com/callback"},
            {"redirect_uri": "https://app.example.com/callback/more"},
            {"redirect_uri": "https://app.example.com/call"},
            # The registered addresses have a blank line between them
            {"redirect_uri": ""},
        ):
            with self.subTest(params):
                self.assertEqual(self.authorize(**params).status_code, 400)

    def test_register_redirect_uris(self):
        self.app.redirect_uris = f"{URI} http://localhost:8000/ bitwarden://callback"
        for uri in (
            "http://app.example.com/callback",
            "app.example.com/callback",
            "https://app.example.com/callback#fragment",
        ):
            with self.subTest(uri), self.assertRaises(ValidationError):
                self.app.redirect_uris = uri

    def test_code_used_twice(self):
        code = self.get_code()
        self.assertEqual(self.exchange(code).status_code, 200)
        self.assert_error(self.exchange(code), 400, "invalid_grant")

    def test_code_with_other_redirect_uri(self):
        code = self.get_code()
        response = self.exchange(code, redirect_uri=OTHER_URI)
        self.assert_error(response, 400, "invalid_grant")
        # The failed attempt used the code, so there is no second try
        self.assert_error(self.exchange(code), 400, "invalid_grant")

    def test_code_of_another_app(self):
        other = self.app.copy({"identifier": "other"})
        secret = other.action_generate_secret()["params"]["message"]
        code = self.get_code()
        response = self.exchange(code, client_id="other", client_secret=secret)
        self.assert_error(response, 400, "invalid_grant")

    def test_pkce(self):
        """Whoever steals a code can't use it without the verifier."""
        response = self.exchange(self.get_code(**PKCE), code_verifier="wrong")
        self.assert_error(response, 400, "invalid_grant")
        response = self.exchange(self.get_code(**PKCE))
        self.assert_error(response, 400, "invalid_grant")
        # The app uses PKCE, but someone removed the challenge from the link
        response = self.exchange(self.get_code(), code_verifier=VERIFIER)
        self.assert_error(response, 400, "invalid_grant")

    def test_expiration(self):
        code = self.get_code()
        token = self.exchange(self.get_code()).json()["access_token"]
        with freeze_time(datetime.now() + timedelta(seconds=61)):
            self.assert_error(self.exchange(code), 400, "invalid_grant")
        with freeze_time(datetime.now() + timedelta(hours=1)):
            self.assert_error(self.userinfo(token), 401, "invalid_token")

    def test_app_authentication(self):
        code = self.get_code()
        response = self.exchange(code, client_secret="wrong")
        self.assert_error(response, 401, "invalid_client")
        self.assertIn("Basic", response.headers["WWW-Authenticate"])
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": URI}
        # Refused in the URL, because URLs end up in logs
        params = {"client_id": APP, "client_secret": self.secret}
        response = self.url_open("/oidc/token", data, params=params)
        self.assert_error(response, 401, "invalid_client")
        # Accepted with HTTP Basic, where "my app" is sent as "my+app"
        basic = base64.b64encode(f"my+app:{self.secret}".encode()).decode()
        headers = {"Authorization": f"Basic {basic}"}
        response = self.url_open("/oidc/token", data, headers=headers)
        self.assertEqual(response.status_code, 200)
        response = self.exchange(self.get_code(), grant_type="refresh_token")
        self.assert_error(response, 400, "unsupported_grant_type")
        # New apps have no secret, and an empty one must not work
        self.app.client_secret_hash = False
        response = self.exchange(self.get_code(), client_secret="")
        self.assert_error(response, 401, "invalid_client")

    def test_userinfo_token(self):
        # Being logged in to Odoo is not enough, a token is needed
        response = self.url_open("/oidc/userinfo")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
        id_token = self.exchange(self.get_code()).json()["id_token"]
        # Signed by Odoo too, but for another use
        signup_token = hash_sign(self.env(su=True), "signup", self.user.id)
        for token in ("garbage", id_token, signup_token):
            with self.subTest(token):
                response = self.userinfo(token)
                self.assert_error(response, 401, "invalid_token")
                self.assertIn("invalid_token", response.headers["WWW-Authenticate"])

    def test_access_rights(self):
        app = self.app.with_user(self.user)
        with self.assertRaises(AccessError):
            app.read(["identifier"])
        with self.assertRaises(AccessError):
            app.action_generate_secret()
        # Not even administrators can read the codes
        admin = self.env.ref("base.user_admin")
        with self.assertRaises(AccessError):
            self.env["oidc.server.code"].with_user(admin).search_count([])

    def test_neutralize(self):
        """A copy of the database can't sign tokens or use secrets of the original."""
        self.url_open("/oidc/jwks")  # Creates the key. The next call could cache it.
        old_key = self.url_open("/oidc/jwks").json()["keys"][0]
        for query in neutralize.get_neutralization_queries(["auth_oidc_server"]):
            self.env.cr.execute(query)
        new_key = self.url_open("/oidc/jwks").json()["keys"][0]
        self.assertNotEqual(new_key["kid"], old_key["kid"])
        self.assert_error(self.exchange(self.get_code()), 401, "invalid_client")
