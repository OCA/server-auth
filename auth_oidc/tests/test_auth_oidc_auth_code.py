# Copyright 2021 ACSONE SA/NV <https://acsone.eu>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import base64
import contextlib
import hashlib
import json
import logging
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import responses
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwt
from jose.exceptions import JWTError
from jose.utils import long_to_base64

import odoo
from odoo.exceptions import AccessDenied
from odoo.tests import common

from odoo.addons.http_routing.tests.common import MockRequest as _MockRequest

from ..controllers.main import OpenIDLogin

BASE_URL = f"http://localhost:{odoo.tools.config['http_port']}"


@contextlib.contextmanager
def MockRequest(env):
    with _MockRequest(env) as request:
        request.httprequest.url_root = BASE_URL + "/"
        request.params = {}
        yield request


class TestAuthOIDCAuthorizationCodeFlow(common.HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (
            cls.rsa_key_pem,
            cls.rsa_key_public_pem,
            cls.rsa_key_public_jwk,
        ) = cls._generate_key()
        _, cls.second_key_public_pem, _ = cls._generate_key()

    @staticmethod
    def _generate_key():
        rsa_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=4096,
        )
        rsa_key_pem = rsa_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ).decode("utf8")
        rsa_key_public = rsa_key.public_key()
        rsa_key_public_pem = rsa_key_public.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf8")
        jwk = {
            # https://datatracker.ietf.org/doc/html/rfc7518#section-6.1
            "kty": "RSA",
            "use": "sig",
            "n": long_to_base64(rsa_key_public.public_numbers().n).decode("utf-8"),
            "e": long_to_base64(rsa_key_public.public_numbers().e).decode("utf-8"),
        }
        return rsa_key_pem, rsa_key_public_pem, jwk

    def setUp(self):
        super().setUp()
        # set up our test provider to bind the test user to it
        self.provider_rec = self.env["auth.oauth.provider"].create(
            {
                "name": "OAuth Provider for TestAuthOIDCAuthorizationCodeFlow",
                "client_id": "auth_oidc-test",
                "enabled": True,
                "body": "Config of an oauth provider for tests",
                "scope": "openid email",
                "flow": "id_token_code",
                "auth_endpoint": "http://localhost:8080/auth/realms/master/protocol/openid-connect/auth",
                "token_endpoint": "http://localhost:8080/auth/realms/master/protocol/openid-connect/token",
                "jwks_uri": "http://localhost:8080/auth/realms/master/protocol/openid-connect/certs",
            }
        )
        self.assertEqual(len(self.provider_rec), 1)

    def test_auth_link(self):
        """Test that the authentication link is correct."""
        # disable existing providers except our test provider
        self.env["auth.oauth.provider"].search(
            [("client_id", "!=", "auth_oidc-test")]
        ).write({"enabled": False})
        with MockRequest(self.env):
            providers = OpenIDLogin().list_providers()
            self.assertEqual(len(providers), 1)
            auth_link = providers[0]["auth_link"]
            assert auth_link.startswith(self.provider_rec.auth_endpoint)
            params = parse_qs(urlparse(auth_link).query)
            self.assertEqual(params["response_type"], ["code"])
            self.assertEqual(params["client_id"], [self.provider_rec.client_id])
            self.assertEqual(params["scope"], ["openid email"])
            expected_challenge = (
                base64.urlsafe_b64encode(
                    hashlib.sha256(self.provider_rec.code_verifier.encode()).digest()
                )
                .rstrip(b"=")
                .decode()
            )
            self.assertEqual(params["code_challenge"], [expected_challenge])
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertTrue(params["nonce"])
            self.assertTrue(params["state"])
            self.assertEqual(params["redirect_uri"], [BASE_URL + "/auth_oauth/signin"])

    def _prepare_login_test_user(self):
        user = self.env["res.users"].create(
            {
                "login": "auth_oidc_test_user",
                "name": "Auth OIDC Test User",
            }
        )
        user.write({"oauth_provider_id": self.provider_rec.id, "oauth_uid": user.login})
        return user

    def _prepare_login_test_responses(
        self, access_token="42", id_token_body=None, id_token_headers=None, keys=None
    ):
        if id_token_body is None:
            id_token_body = {}
        if id_token_headers is None:
            id_token_headers = {"kid": "the_key_id"}
        responses.add(
            responses.POST,
            "http://localhost:8080/auth/realms/master/protocol/openid-connect/token",
            json={
                "access_token": access_token,
                "id_token": jwt.encode(
                    id_token_body,
                    self.rsa_key_pem,
                    algorithm="RS256",
                    headers=id_token_headers,
                ),
            },
        )
        if keys is None:
            if "kid" in id_token_headers:
                keys = [{"kid": "the_key_id", "keys": [self.rsa_key_public_pem]}]
            else:
                keys = [{"keys": [self.rsa_key_public_pem]}]
        responses.add(
            responses.GET,
            "http://localhost:8080/auth/realms/master/protocol/openid-connect/certs",
            json={"keys": keys},
        )

    @responses.activate
    def test_login(self):
        """Test that login works"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(id_token_body={"user_id": user.login})

        params = {"state": json.dumps({})}
        with MockRequest(self.env):
            _db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                params,
            )
        self.assertEqual(token, "42")
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_without_kid(self):
        """Test that login works when ID Token has no kid in header"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            id_token_headers={},
            access_token=chr(42),
        )

        params = {"state": json.dumps({})}
        with MockRequest(self.env):
            _db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                params,
            )
        self.assertEqual(token, "*")
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_sub_claim(self):
        """Test that login works when ID Token contains only standard claims"""
        self.provider_rec.token_map = False
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"sub": user.login}, access_token="1764"
        )

        params = {"state": json.dumps({})}
        with MockRequest(self.env):
            _db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                params,
            )
        self.assertEqual(token, "1764")
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_without_kid_multiple_keys_in_jwks(self):
        """
        Test that login fails if no kid is provided in ID Token and JWKS has multiple
        keys
        """
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            id_token_headers={},
            access_token="6*7",
            keys=[
                {"kid": "other_key_id", "keys": [self.second_key_public_pem]},
                {"kid": "the_key_id", "keys": [self.rsa_key_public_pem]},
            ],
        )

        with (
            self.assertRaises(
                JWTError,
                msg="OpenID Connect requires kid to be set if there is"
                " more than one key in the JWKS",
            ),
            MockRequest(self.env),
        ):
            self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )

    @responses.activate
    def test_login_without_matching_key(self):
        """Test that login fails if no matching key can be found"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            id_token_headers={},
            access_token="168/4",
            keys=[{"kid": "other_key_id", "keys": [self.second_key_public_pem]}],
        )

        with self.assertRaises(JWTError), MockRequest(self.env):
            self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )

    @responses.activate
    def test_login_without_any_key(self):
        """Test that login fails if no key is provided by JWKS"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            id_token_headers={},
            access_token="168/4",
            keys=[],
        )

        with (
            self.assertRaises(AccessDenied),
            MockRequest(self.env),
            self.assertLogs(level=logging.ERROR) as logs,
        ):
            self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(logs.records[0].levelno, logging.ERROR)
        self.assertEqual(
            "ERROR:odoo.addons.auth_oidc.models.res_users:user_id claim not found in"
            " id_token (after mapping).",
            logs.output[0],
        )

    @responses.activate
    def test_login_with_multiple_keys_in_jwks(self):
        """Test that login works with multiple keys present in jwks"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            access_token="2*3*7",
            keys=[
                {"kid": "other_key_id", "keys": [self.second_key_public_pem]},
                {"kid": "the_key_id", "keys": [self.rsa_key_public_pem]},
            ],
        )

        with MockRequest(self.env):
            _db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )
        self.assertEqual(token, "2*3*7")
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_multiple_keys_in_jwks_same_kid(self):
        """Test that login works with multiple keys with the same kid present in jwks"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            access_token="84/2",
            keys=[
                {"kid": "the_key_id", "keys": [self.second_key_public_pem]},
                {"kid": "the_key_id", "keys": [self.rsa_key_public_pem]},
            ],
        )

        with MockRequest(self.env):
            _db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )
        self.assertEqual(token, "84/2")
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_jwk_format(self):
        """Test that login works with proper jwks format"""
        user = self._prepare_login_test_user()
        self.rsa_key_public_jwk["kid"] = "the_key_id"
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            keys=[self.rsa_key_public_jwk],
            access_token="122/3",
        )

        with MockRequest(self.env):
            _db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )
        self.assertEqual(token, "122/3")
        self.assertEqual(login, user.login)

    def _auth_link_params(self):
        """Return the parameters of the auth link of the test provider."""
        self.env["auth.oauth.provider"].search(
            [("client_id", "!=", "auth_oidc-test")]
        ).write({"enabled": False})
        with MockRequest(self.env):
            (provider,) = OpenIDLogin().list_providers()
        return parse_qs(urlparse(provider["auth_link"]).query)

    def test_auth_link_implicit_flow(self):
        """The implicit flow asks for an id_token and an access_token"""
        self.provider_rec.flow = "id_token"
        params = self._auth_link_params()
        self.assertEqual(params["response_type"], ["id_token token"])
        self.assertTrue(params["nonce"][0])
        self.assertTrue(params["code_challenge"][0])

    def test_auth_link_scope_without_openid_is_reported(self):
        """The scope is kept as configured, but a missing openid is logged"""
        self.provider_rec.scope = "email profile"
        with self.assertLogs("odoo.addons.auth_oidc.controllers.main", "ERROR") as logs:
            params = self._auth_link_params()
        self.assertIn("scope must contain 'openid'", logs.output[0])
        self.assertEqual(params["scope"], ["email profile"])

    @responses.activate
    def test_token_request(self):
        """The client secret is sent with HTTP Basic, the rest in the body."""
        self.provider_rec.client_secret = "s3cr:et"
        responses.add(
            responses.POST,
            self.provider_rec.token_endpoint,
            json={"access_token": "at", "id_token": "it"},
        )
        with MockRequest(self.env):
            tokens = self.env["res.users"]._auth_oauth_get_tokens_auth_code_flow(
                self.provider_rec, {"code": "the-code"}
            )
        self.assertEqual(tokens, ("at", "it"))
        request = responses.calls[0].request
        basic = base64.b64encode(b"auth_oidc-test:s3cr:et").decode()
        self.assertEqual(request.headers["Authorization"], f"Basic {basic}")
        self.assertEqual(
            parse_qs(request.body),
            {
                "client_id": ["auth_oidc-test"],
                "grant_type": ["authorization_code"],
                "code": ["the-code"],
                "code_verifier": [self.provider_rec.code_verifier],
                "redirect_uri": [BASE_URL + "/auth_oauth/signin"],
            },
        )

    def _implicit_login(self, params):
        """auth_oauth() with the implicit flow, the ID token being valid."""
        self.provider_rec.flow = "id_token"
        provider_class = type(self.provider_rec)
        with (
            patch.object(provider_class, "_parse_id_token", return_value={"sub": "u"}),
            MockRequest(self.env),
        ):
            return self.env["res.users"].auth_oauth(
                self.provider_rec.id, dict(params, state=json.dumps({}))
            )

    def test_login_implicit_flow(self):
        """Test that login works with the tokens of the callback parameters"""
        user = self._prepare_login_test_user()
        users_class = type(self.env["res.users"])
        with patch.object(users_class, "_auth_oauth_signin", return_value=user.login):
            _db, login, token = self._implicit_login(
                {"access_token": "42", "id_token": "it"}
            )
        self.assertEqual((login, token), (user.login, "42"))

    def test_login_denied_without_tokens_or_login(self):
        users_class = type(self.env["res.users"])
        cases = (
            ({"id_token": "it"}, "No access_token in response."),
            ({"access_token": "at"}, "No id_token in response."),
        )
        for params, message in cases:
            with (
                self.subTest(message=message),
                self.assertRaises(AccessDenied),
                self.assertLogs(
                    "odoo.addons.auth_oidc.models.res_users", "ERROR"
                ) as logs,
            ):
                self._implicit_login(params)
            self.assertIn(message, logs.output[0])
        with (
            self.subTest("no login"),
            patch.object(users_class, "_auth_oauth_signin", return_value=False),
            self.assertRaises(AccessDenied),
        ):
            self._implicit_login({"access_token": "at", "id_token": "it"})

    def test_other_flows_are_delegated_to_auth_oauth(self):
        """Providers that are not OpenID Connect providers are left alone"""
        self.provider_rec.flow = "access_token"
        params = {"state": json.dumps({}), "access_token": "at"}
        with patch(
            "odoo.addons.auth_oauth.models.res_users.ResUsers.auth_oauth",
            return_value="core",
        ) as core_auth_oauth:
            result = self.env["res.users"].auth_oauth(self.provider_rec.id, params)
        self.assertEqual(result, "core")
        core_auth_oauth.assert_called_once_with(self.provider_rec.id, params)
