# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Helpers for the tests of the native app modules."""

from odoo.tests import HttpCase

from .. import rate_limit


def open_signup(env, scope="b2c"):
    """Free signup, with or without the website module (which has it per website)."""
    env["ir.config_parameter"].set_str("auth_signup.invitation_scope", scope)
    if "website" in env and "auth_signup_uninvited" in env["website"]._fields:
        env["website"].search([]).auth_signup_uninvited = scope


class NativeAppHttpCase(HttpCase):
    """Signup open, rate limits reset for each test."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        open_signup(cls.env)

    def setUp(self):
        super().setUp()
        rate_limit.requests_by_key.clear()

    def find_user(self, login="ann@example.com"):
        return self.env["res.users"].search([("login", "=", login)])

    def session_uid(self):
        return self.make_jsonrpc_request("/web/session/get_session_info", {})["uid"]
