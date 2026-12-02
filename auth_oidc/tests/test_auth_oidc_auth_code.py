# Copyright 2021 ACSONE SA/NV <https://acsone.eu>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import base64
import contextlib
import hashlib
import json
import logging
import time
from urllib.parse import parse_qs, urlparse

import jwt
import responses
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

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
        cls.rsa_key_pem, cls.rsa_key_public_jwk = cls._generate_key()
        _, cls.second_key_public_jwk = cls._generate_key()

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
        # https://datatracker.ietf.org/doc/html/rfc7518#section-6.3
        jwk = RSAAlgorithm.to_jwk(rsa_key.public_key(), as_dict=True)
        jwk["use"] = "sig"
        return rsa_key_pem, jwk

    @staticmethod
    def _with_kid(jwk, kid):
        return dict(jwk, kid=kid)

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
        ).write(dict(enabled=False))
        with MockRequest(self.env):
            providers = OpenIDLogin().list_providers()
            self.assertEqual(len(providers), 1)
            auth_link = providers[0]["auth_link"]
            assert auth_link.startswith(self.provider_rec.auth_endpoint)
            params = parse_qs(urlparse(auth_link).query)
            self.assertEqual(params["response_type"], ["code"])
            self.assertEqual(params["client_id"], [self.provider_rec.client_id])
            self.assertEqual(params["scope"], ["openid email"])
            self.assertTrue(params["code_challenge"])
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
        self,
        access_token="42",
        id_token_body=None,
        id_token_headers=None,
        keys=None,
        algorithm="RS256",
        signing_key=None,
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
                    signing_key or self.rsa_key_pem,
                    algorithm=algorithm,
                    headers=id_token_headers,
                ),
            },
        )
        if keys is None:
            if "kid" in id_token_headers:
                keys = [self._with_kid(self.rsa_key_public_jwk, "the_key_id")]
            else:
                keys = [self.rsa_key_public_jwk]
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
            db, login, token = self.env["res.users"].auth_oauth(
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
            db, login, token = self.env["res.users"].auth_oauth(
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
            db, login, token = self.env["res.users"].auth_oauth(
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
                self._with_kid(self.second_key_public_jwk, "other_key_id"),
                self._with_kid(self.rsa_key_public_jwk, "the_key_id"),
            ],
        )

        with self.assertRaisesRegex(
            jwt.InvalidTokenError,
            "OpenID Connect requires kid to be set if there is"
            " more than one key in the JWKS",
        ):
            with MockRequest(self.env):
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
            keys=[self._with_kid(self.second_key_public_jwk, "other_key_id")],
        )

        with self.assertRaises(jwt.InvalidSignatureError):
            with MockRequest(self.env):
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

        with self.assertRaises(AccessDenied):
            with MockRequest(self.env):
                with self.assertLogs(level=logging.ERROR) as logs:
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
                self._with_kid(self.second_key_public_jwk, "other_key_id"),
                self._with_kid(self.rsa_key_public_jwk, "the_key_id"),
            ],
        )

        with MockRequest(self.env):
            db, login, token = self.env["res.users"].auth_oauth(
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
                self._with_kid(self.second_key_public_jwk, "the_key_id"),
                self._with_kid(self.rsa_key_public_jwk, "the_key_id"),
            ],
        )

        with MockRequest(self.env):
            db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )
        self.assertEqual(token, "84/2")
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_jwk_format(self):
        """Test that login works with proper jwks format"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            keys=[self._with_kid(self.rsa_key_public_jwk, "the_key_id")],
            access_token="122/3",
        )

        with MockRequest(self.env):
            db, login, token = self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )
        self.assertEqual(token, "122/3")
        self.assertEqual(login, user.login)

    def _login(self):
        with MockRequest(self.env):
            return self.env["res.users"].auth_oauth(
                self.provider_rec.id,
                {"state": json.dumps({})},
            )

    @staticmethod
    def _at_hash(access_token):
        digest = hashlib.sha256(access_token.encode()).digest()
        return base64.urlsafe_b64encode(digest[:16]).rstrip(b"=").decode()

    @responses.activate
    def test_login_with_at_hash(self):
        """Test that login works when the at_hash claim matches the access token"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "at_hash": self._at_hash("42")},
        )
        db, login, token = self._login()
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_wrong_at_hash(self):
        """Test that login fails when the at_hash claim does not match"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "at_hash": self._at_hash("43")},
        )
        with self.assertRaisesRegex(
            jwt.InvalidTokenError, "at_hash claim does not match access_token"
        ):
            self._login()

    @responses.activate
    def test_login_with_audience(self):
        """Test that login works when the aud claim contains the client id"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "aud": ["other", "auth_oidc-test"]},
        )
        db, login, token = self._login()
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_wrong_audience(self):
        """Test that login fails when the aud claim is for another client"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "aud": "other"},
        )
        with self.assertRaises(jwt.InvalidAudienceError):
            self._login()

    @responses.activate
    def test_login_expired(self):
        """Test that login fails when the ID Token has expired"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "exp": int(time.time()) - 60},
        )
        with self.assertRaises(jwt.ExpiredSignatureError):
            self._login()

    @responses.activate
    def test_login_issued_in_the_future(self):
        """Test that a small clock difference with the provider is accepted"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "iat": int(time.time()) + 60},
        )
        db, login, token = self._login()
        self.assertEqual(login, user.login)

    @responses.activate
    def test_login_with_invalid_iat(self):
        """Test that login fails when the iat claim is not a number"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login, "iat": "yesterday"},
        )
        with self.assertRaises(jwt.InvalidIssuedAtError):
            self._login()

    @responses.activate
    def test_login_with_unsupported_algorithm(self):
        """Test that login fails when the ID Token is not signed with RS256"""
        user = self._prepare_login_test_user()
        self._prepare_login_test_responses(
            id_token_body={"user_id": user.login},
            algorithm="HS256",
            signing_key="a" * 32,
        )
        with self.assertRaisesRegex(
            jwt.InvalidAlgorithmError, "The specified alg value is not allowed"
        ):
            self._login()
