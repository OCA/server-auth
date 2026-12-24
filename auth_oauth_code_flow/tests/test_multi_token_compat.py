# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Coexistence with ``auth_oauth_multi_token``.

This addon does not depend on ``auth_oauth_multi_token``. When both are
installed, the latter extends the same ``res.users`` methods for *every* OAuth
provider, so these tests run against the real, un-isolated method chain.
They are skipped when ``auth_oauth_multi_token`` is not installed.

What is expected, and why:

* Users already linked to the provider account can log in through the code
  flow, and every login is recorded as an additional token.
* A first-time OAuth identity is refused. That is the multi-token addon's
  own policy for all providers (it only signs in known OAuth identities),
  not something this addon decides or works around.
"""

from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from .common import PROFILE, TestCodeFlowCommon, make_response


@tagged("post_install", "-at_install")
class TestMultiTokenCoexistence(TestCodeFlowCommon):
    isolate_foreign_overrides = False

    def setUp(self):
        super().setUp()
        if "auth.oauth.multi.token" not in self.env:
            self.skipTest("auth_oauth_multi_token is not installed")
        self.MultiToken = self.env["auth.oauth.multi.token"]

    def _linked_user(self):
        return self.Users.create(
            {
                "name": "Linked",
                "login": "linked-user",
                "oauth_provider_id": self.provider.id,
                "oauth_uid": str(PROFILE["id"]),
            }
        )

    def _login_with_token(self, access_token, nonce):
        token = make_response({"access_token": access_token, "token_type": "bearer"})
        return self._login(self._http(token=token, emails=[]), self._begin(nonce=nonce))

    def test_linked_user_logs_in_and_every_login_adds_a_token(self):
        user = self._linked_user()
        for i in (1, 2):
            db, login, token = self._login_with_token(f"gho_{i}", f"n-{i}")
            self.assertEqual(login, "linked-user")
            self.assertEqual(token, f"gho_{i}")
        tokens = self.MultiToken.search([("user_id", "=", user.id)])
        self.assertEqual(
            sorted(tokens.mapped("oauth_access_token")), ["gho_1", "gho_2"]
        )

    def test_first_time_identity_is_refused_by_multi_token_policy(self):
        users_before = self.Users.with_context(active_test=False).search_count([])
        with self.assertRaises(AccessDenied):
            # the controller rolls back on AccessDenied; do the same here
            with self.env.cr.savepoint():
                self._login_with_token("gho_new", "n-new")
        self.assertEqual(
            self.Users.with_context(active_test=False).search_count([]), users_before
        )
        self.assertFalse(self.Users.search([("oauth_uid", "=", str(PROFILE["id"]))]))
