# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
from unittest.mock import patch

from odoo.tests import BaseCase, JsonRpcException, tagged

from odoo.addons.auth_native_app_base.controllers.main import client_data_hash
from odoo.addons.auth_native_app_base.tests.common import NativeAppHttpCase

from .. import key_attestation
from ..controllers import main as android_signup
from .key_fixtures import PACKAGE_NAME, SIGNATURE_DIGEST, FakeGoogleAuthority

NAME = "Ann"
PASSWORD = "a long and good password"


@tagged("post_install", "-at_install")
class TestAndroidSignupRoute(NativeAppHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"]
        params.set_str(android_signup.PARAM_PREFIX + "package_name", PACKAGE_NAME)
        params.set_str(
            android_signup.PARAM_PREFIX + "signature_digests",
            f"{SIGNATURE_DIGEST}, not a digest",
        )
        cls.authority = FakeGoogleAuthority()

    def setUp(self):
        super().setUp()
        patches = [
            # The test CA instead of Google's, and no download of the revocation list.
            patch.object(
                key_attestation,
                "load_roots",
                return_value=self.authority.root_public_keys,
            ),
            patch.object(android_signup, "revoked_serials", return_value=frozenset()),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def challenge(self):
        return self.make_jsonrpc_request("/auth_signup_app_attest_android/challenge")[
            "challenge"
        ]

    def signup(self, challenge, login="ann@example.com", chain=None):
        if chain is None:
            chain = self.authority.chain(client_data_hash(challenge, login, NAME))
        return self.make_jsonrpc_request(
            "/auth_signup_app_attest_android/signup",
            {
                "challenge": challenge,
                "certificate_chain": [base64.b64encode(der).decode() for der in chain],
                "name": NAME,
                "login": login,
                "password": PASSWORD,
            },
        )

    def test_signup_creates_and_signs_in_account(self):
        info = self.signup(self.challenge())
        user = self.env["res.users"].search([("login", "=", "ann@example.com")])
        self.assertEqual(info["uid"], user.id)
        self.assertTrue(user._is_portal())
        self.assertEqual(user.app_signup_platform, "android")
        key = self.env["auth.app.attest.key"].search([("user_id", "=", user.id)])
        self.assertEqual(key.environment, "android_tee")
        session = self.make_jsonrpc_request("/web/session/get_session_info")
        self.assertEqual(session["uid"], user.id)

    def test_chain_for_other_account_is_rejected(self):
        """The attestation covers the account data: it can't be reused for another
        email address."""
        challenge = self.challenge()
        chain = self.authority.chain(
            client_data_hash(challenge, "ann@example.com", NAME)
        )
        with self.assertRaises(JsonRpcException):
            self.signup(challenge, login="eve@example.com", chain=chain)
        self.assertFalse(
            self.env["res.users"].search([("login", "=", "eve@example.com")])
        )

    def test_key_can_sign_up_only_once(self):
        challenge = self.challenge()
        chain = self.authority.chain(
            client_data_hash(challenge, "ann@example.com", NAME)
        )
        self.signup(challenge, chain=chain)
        self.make_jsonrpc_request("/web/session/destroy")
        # The email address is free again (the key record stays with the old account),
        # so the reused key is the only reason to refuse.
        first = self.env["res.users"].search([("login", "=", "ann@example.com")])
        first.login = "old@example.com"
        with self.assertRaises(JsonRpcException):
            self.signup(challenge, chain=chain)
        self.assertFalse(
            self.env["res.users"].search([("login", "=", "ann@example.com")])
        )

    def test_forged_challenge_and_bad_chains_are_rejected(self):
        with self.assertRaises(JsonRpcException):
            self.signup("123.abc.forged")
        for chain in ([], [b"x"], [b"x", b"y"]):
            with self.assertRaises(JsonRpcException):
                self.signup(self.challenge(), chain=chain)
        self.assertFalse(
            self.env["res.users"].search([("login", "=", "ann@example.com")])
        )

    def test_not_set_up(self):
        self.env["ir.config_parameter"].set_str(
            android_signup.PARAM_PREFIX + "signature_digests", ""
        )
        with self.assertRaisesRegex(JsonRpcException, "UserError"):
            self.challenge()
        response = self.url_open("/.well-known/assetlinks.json")
        packages = [item["target"]["package_name"] for item in response.json()]
        self.assertNotIn(PACKAGE_NAME, packages)

    def test_asset_links(self):
        response = self.url_open("/.well-known/assetlinks.json")
        self.assertEqual(response.status_code, 200)
        statements = {item["target"]["package_name"]: item for item in response.json()}
        # Odoo's own apps stay.
        self.assertIn("com.odoo.mobile", statements)
        ours = statements[PACKAGE_NAME]
        self.assertIn("delegate_permission/common.handle_all_urls", ours["relation"])
        fingerprint = ours["target"]["sha256_cert_fingerprints"]
        self.assertEqual(len(fingerprint), 1)
        self.assertEqual(fingerprint[0].replace(":", "").lower(), SIGNATURE_DIGEST)
        self.assertEqual(fingerprint[0], fingerprint[0].upper())


class TestRevocationList(BaseCase):
    def test_download_failure_keeps_signups_possible(self):
        android_signup._status.update(serials=frozenset(), valid_until=0.0)
        with patch.object(
            android_signup.requests,
            "get",
            side_effect=android_signup.requests.ConnectionError("offline"),
        ):
            self.assertEqual(android_signup.revoked_serials(), frozenset())
        android_signup._status.update(valid_until=0.0)

    def test_download(self):
        android_signup._status.update(serials=frozenset(), valid_until=0.0)
        response = patch.object(android_signup.requests, "get").start()
        self.addCleanup(patch.stopall)
        response.return_value.json.return_value = {
            "entries": {"00Ab12": {"status": "REVOKED"}}
        }
        self.assertEqual(android_signup.revoked_serials(), {"ab12"})
        android_signup._status.update(valid_until=0.0)
