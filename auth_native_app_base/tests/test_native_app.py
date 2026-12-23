# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib

from psycopg2 import IntegrityError

from odoo.tests import BaseCase, JsonRpcException, TransactionCase, tagged
from odoo.tools import mute_logger

from ..controllers import main
from .common import NativeAppHttpCase, open_signup


@tagged("post_install", "-at_install")
class TestChallengeRoute(NativeAppHttpCase):
    def challenge(self):
        return self.make_jsonrpc_request("/auth_native_app_base/signup/challenge")

    def test_challenge(self):
        result = self.challenge()
        self.assertEqual(result["expires_in"], main.CHALLENGE_LIFETIME)
        timestamp, random_part, signature = result["challenge"].split(".")
        self.assertTrue(timestamp.isdigit())
        self.assertTrue(random_part and signature)
        self.assertNotEqual(result["challenge"], self.challenge()["challenge"])

    def test_closed_signup_is_rejected(self):
        open_signup(self.env, "b2b")
        with self.assertRaisesRegex(JsonRpcException, "UserError"):
            self.challenge()

    def test_rate_limit(self):
        limit, _window = main.RATE_LIMITS["challenge"]
        for _index in range(limit):
            self.challenge()
        with self.assertRaisesRegex(JsonRpcException, "RateLimitError"):
            self.challenge()


class TestHelpers(BaseCase):
    def test_client_data_hash(self):
        self.assertEqual(
            main.client_data_hash("c", "ann@example.com", "Ann"),
            hashlib.sha256(b"c\nann@example.com\nAnn").digest(),
        )
        self.assertNotEqual(
            main.client_data_hash("c", "ann@example.com", "Ann"),
            main.client_data_hash("c", "eve@example.com", "Ann"),
        )

    def test_split_list(self):
        self.assertEqual(main.split_list(" a, ,b,"), ["a", "b"])
        self.assertEqual(main.split_list(False), [])


class TestAttestKey(TransactionCase):
    def test_key_is_unique(self):
        Key = self.env["auth.app.attest.key"]
        # The platform modules add the environments; any value of the column works
        # for the constraint.
        self.env.cr.execute(
            "INSERT INTO auth_app_attest_key (key_id, environment) VALUES ('k', 'x')"
        )
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.env.cr.savepoint(),
        ):
            self.env.cr.execute(
                "INSERT INTO auth_app_attest_key (key_id, environment) "
                "VALUES ('k', 'y')"
            )
        self.assertEqual(Key.search_count([("key_id", "=", "k")]), 1)
