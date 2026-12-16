# Copyright 2026 Trobz (<https://trobz.com>)
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

from unittest import mock

from odoo.tests.common import HttpCase, get_db_name, new_test_user, tagged
from odoo.tools import mute_logger

GUESSABLE_MSG = "This password is too easy to guess"


@tagged("-at_install", "post_install")
class TestPasswordGuessableSignup(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_bool("password_security.common", True)
        params.set_bool("password_security.contextual", True)
        params.set_str("auth_signup.invitation_scope", "b2c")

    def _post(self, url, data):
        if not getattr(self, "session", None):
            self.authenticate(None, None)
        data = dict(data, csrf_token=self.csrf_token())
        with mock.patch("odoo.http.router.db_filter") as db_filter:
            db_filter.side_effect = lambda dbs, host=None: [get_db_name()]
            response = self.url_open(url, data=data)
        response.raise_for_status()
        return response

    def signup(self, login, password, token=None):
        data = {
            "login": login,
            "name": login.split("@")[0].title(),
            "password": password,
            "confirm_password": password,
        }
        if token:
            data["token"] = token
        return self._post("/web/signup", data)

    def test_signup_common_rejected_in_form(self):
        response = self.signup("hammondgeorge@example.com", "Welcome2026!")
        self.assertEqual(response.request.path_url, "/web/signup")
        self.assertIn(GUESSABLE_MSG, response.text)
        self.assertFalse(
            self.env["res.users"].search([("login", "=", "hammondgeorge@example.com")])
        )

    @mute_logger("odoo.addons.auth_signup.controllers.main")
    def test_signup_contextual_rejected_in_form(self):
        """No preliminary check on the public user's context, but the target
        user's context is checked when the user is created"""
        response = self.signup("hammondgeorge@example.com", "Hammondgeorge2026!")
        self.assertEqual(response.request.path_url, "/web/signup")
        self.assertIn(GUESSABLE_MSG, response.text)
        self.assertFalse(
            self.env["res.users"].search([("login", "=", "hammondgeorge@example.com")])
        )

    def test_reset_token_kept_when_password_refused(self):
        """A refused password does not burn the reset link"""
        bob = new_test_user(self.env, login="robertsmith", password="Tq4#Brn!8wLx")
        bob.partner_id.signup_prepare(signup_type="reset")
        token = bob.partner_id.sudo()._generate_signup_token()
        data = {"token": token, "login": "robertsmith"}
        response = self._post(
            "/web/reset_password",
            dict(data, password="Welcome2026!", confirm_password="Welcome2026!"),
        )
        self.assertIn(GUESSABLE_MSG, response.text)
        bob.partner_id.invalidate_recordset()
        self.assertEqual(bob.partner_id.signup_type, "reset")
        self.assertEqual(
            self.env["res.partner"]._get_partner_from_token(token), bob.partner_id
        )

    def test_signup_public_user_context_ignored(self):
        """The public user's own data does not reject the new user's password"""
        self.signup("hammondgeorge@example.com", "Publicuser2026!")
        self.assertTrue(
            self.env["res.users"].search([("login", "=", "hammondgeorge@example.com")])
        )

    def test_reset_other_user_while_logged_in(self):
        """Reset Bob's password through his token while logged in as Alice:
        Bob's context and history apply, Alice's do not"""
        alice_password = "Kx9!mQ2#vL7z"
        new_test_user(self.env, login="alicewong", password=alice_password)
        bob = new_test_user(self.env, login="robertsmith", password="Tq4#Brn!8wLx")
        bob.partner_id.signup_prepare(signup_type="reset")
        token = bob.partner_id.sudo()._generate_signup_token()
        self.authenticate("alicewong", alice_password)

        response = self._post(
            "/web/reset_password",
            {
                "token": token,
                "login": "robertsmith",
                "password": "Robertsmith2026!",
                "confirm_password": "Robertsmith2026!",
            },
        )
        self.assertIn(GUESSABLE_MSG, response.text)

        # Derived from Alice's login, and in Alice's history: fine for Bob
        for password in ("Alicewong2026!", alice_password):
            with self.subTest(password=password):
                bob.partner_id.signup_prepare(signup_type="reset")
                self.authenticate("alicewong", alice_password)
                response = self._post(
                    "/web/reset_password",
                    {
                        "token": bob.partner_id.sudo()._generate_signup_token(),
                        "login": "robertsmith",
                        "password": password,
                        "confirm_password": password,
                    },
                )
                self.assertNotIn(GUESSABLE_MSG, response.text)
                self.assertNotIn("Cannot use the most recent", response.text)
                bob.invalidate_recordset()
                # Raises AccessDenied if the password was not set
                bob.with_user(bob)._check_credentials(
                    {"login": "robertsmith", "password": password, "type": "password"},
                    {"interactive": False},
                )
