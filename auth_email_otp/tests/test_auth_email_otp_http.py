# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import re
from unittest.mock import patch

from odoo.http.session import session_store
from odoo.tests import HttpCase, JsonRpcException, tagged
from odoo.tools import config, mute_logger

from odoo.addons.web.controllers.home import Home

from ..models import res_users as res_users_module
from ..models.res_users import mask_email
from .common import (
    EMAIL,
    OTP_LOGGER,
    OTP_URL,
    PASSWORD,
    USERS_LOGGER,
    AuthEmailOtpCommon,
)

WRONG_CODE = "wrong or has expired"
TOO_MANY = "Too many attempts"


@tagged("post_install", "-at_install")
class TestAuthEmailOtpHttp(AuthEmailOtpCommon, HttpCase):
    """The login pages and JSON-RPC routes."""

    def _csrf(self, url=OTP_URL):
        html = self.url_open(url).text
        return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def _request(self, login):
        """Ask the code page for a code."""
        return self.url_open(OTP_URL, data={"csrf_token": self._csrf(), "login": login})

    def _submit(self, login, code, **data):
        """Type a code on the code page."""
        return self.url_open(
            OTP_URL,
            data={
                "csrf_token": self._csrf(),
                "login": login,
                "email_otp_code": code,
                **data,
            },
            allow_redirects=False,
        )

    def _password_login(self, login, password=PASSWORD):
        self.authenticate(None, None)
        return self.url_open(
            "/web/login",
            data={
                "csrf_token": self._csrf("/web/login"),
                "login": login,
                "password": password,
            },
            allow_redirects=False,
        )

    def _session(self):
        sid = self.opener.cookies.get("session_id") or ""
        return session_store().get(sid, keep_sid=True)

    @staticmethod
    def _strip(html, login):
        """``html`` without what differs between two otherwise equal pages."""
        return re.sub(r"[0-9a-f]{40}o\d*", "CSRF", html).replace(login, "LOGIN")

    def _identity_check(self, **credential):
        return self.make_jsonrpc_request("/web/session/identity/check", credential)

    def _identity_code_error(self):
        """The message the dialog shows when asking for a code."""
        with mute_logger("odoo.http"):
            res = self.url_open(
                "/web/session/identity/email_otp",
                json={"jsonrpc": "2.0", "method": "call", "params": {}},
            )
        return res.json()["error"]["data"]["message"]

    # login with a code

    def test_login_with_a_code(self):
        res = self._request(EMAIL)
        self.assertIn('name="email_otp_code"', res.text)
        code = self._mail_code(self._send_queued())
        self.assertNotIn(code, res.text)
        with patch.object(
            Home,
            "_login_redirect",
            lambda self, uid, redirect=None: f"/x?to={redirect}",
        ):
            res = self._submit(
                EMAIL, f" {code[:3]} {code[3:]} ", redirect="/odoo/contacts"
            )
        self.assertEqual(res.status_code, 303)
        self.assertTrue(res.headers["Location"].endswith("/x?to=/odoo/contacts"))
        self.assertEqual(self._session().uid, self.user.id)
        # Once only.
        self.authenticate(None, None)
        res = self._submit(EMAIL, code)
        self.assertEqual(res.status_code, 200)
        self.assertIn(WRONG_CODE, res.text)
        self.assertFalse(self._session().uid)

    def test_logged_in_visit_redirects(self):
        self.authenticate("otp_internal", PASSWORD)
        self.assertEqual(self.url_open(OTP_URL, allow_redirects=False).status_code, 303)

    def test_second_factor_still_applies_after_a_code(self):
        code = self.Otp._issue(self.user)
        users_class = type(self.env["res.users"])
        with (
            self._mfa("totp"),
            patch.object(users_class, "_mfa_url", lambda self: "/web/login/totp"),
        ):
            res = self._submit(EMAIL, code)
        self.assertEqual(res.status_code, 303)
        session = self._session()
        self.assertFalse(session.uid)
        self.assertEqual(session.get("pre_uid"), self.user.id)

    def test_empty_login_asks_for_one(self):
        res = self._request(" ")
        self.assertIn("Please enter your email or login", res.text)
        self.assertFalse(self._logs("send"))

    def test_page_cannot_be_framed_or_cached(self):
        res = self.url_open(OTP_URL)
        self.assertEqual(res.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(
            res.headers["Content-Security-Policy"], "frame-ancestors 'self'"
        )
        self.assertEqual(res.headers["Cache-Control"], "no-cache")

    # answers that do not tell which accounts exist

    def test_same_answers_whether_or_not_the_account_exists(self):
        unknown = "nobody@example.com"
        known_res, unknown_res = self._request(EMAIL), self._request(unknown)
        self.assertEqual(
            self._strip(known_res.text, EMAIL), self._strip(unknown_res.text, unknown)
        )
        code = self._mail_code(self._send_queued())
        # A wrong code, a code revoked after it, and any code for no account.
        self._params(max_failures=1)
        with self.assertLogs(OTP_LOGGER, "WARNING"):
            wrong = self._submit(EMAIL, self._wrong(code))
        revoked = self._submit(EMAIL, code)
        no_account = self._submit(unknown, code)
        self.assertIn(WRONG_CODE, wrong.text)
        expected = self._strip(wrong.text, EMAIL)
        self.assertEqual(self._strip(revoked.text, EMAIL), expected)
        self.assertEqual(self._strip(no_account.text, unknown), expected)

    @mute_logger(USERS_LOGGER)
    def test_user_lockout_looks_like_a_wrong_code(self):
        self._params(max_failures_user=3)
        code = self.Otp._issue(self.user)
        for i in range(3):
            self.Log._log("failure", f"10.0.0.{i}", self.user)
        res = self._submit(EMAIL, code)
        self.assertIn(WRONG_CODE, res.text)
        self.assertNotIn(TOO_MANY, res.text)
        self.assertFalse(self._session().uid)
        self.assertTrue(self._valid_codes(self.user))

    # limits

    @mute_logger(USERS_LOGGER)
    def test_wrong_codes_lock_the_ip_out(self):
        self._params(max_failures_ip=2)
        for i in range(4):
            self._submit(f"stranger{i}@example.com", "123456")
        # The lockout does not extend itself.
        self.assertEqual(len(self._logs("failure")), 2)
        self.assertIn(TOO_MANY, self._request(EMAIL).text)
        self.assertIn(TOO_MANY, self._submit(EMAIL, "123456").text)
        self.assertFalse(self._logs("send"))

    @mute_logger(USERS_LOGGER)
    def test_code_requests_per_ip_are_limited(self):
        self._params(max_sends_ip=2)
        self._request("a@example.com")
        self._request("b@example.com")
        self.assertIn(TOO_MANY, self._request(EMAIL).text)
        self.assertFalse(self._logs("send", login=EMAIL))

    @mute_logger(USERS_LOGGER)
    def test_email_code_refused_outside_its_page(self):
        # Only the code page has the captcha and the limits.
        code = self.Otp._issue(self.user)
        credential = {"type": "email_otp", "login": EMAIL, "email_otp_code": code}
        otp_class = type(self.env["auth.email.otp"])
        with patch.object(otp_class, "_verify", return_value=False) as verify:
            self.url_open(
                "/web/login",
                data={"csrf_token": self._csrf("/web/login"), **credential},
            )
            self.assertFalse(self._session().uid)
            self.authenticate("otp_portal", PASSWORD)
            with mute_logger("odoo.http"), self.assertRaises(JsonRpcException):
                self.make_jsonrpc_request(
                    "/web/dataset/call_kw",
                    {
                        "model": "res.users",
                        "method": "authenticate",
                        "args": [[], credential, {"interactive": True}],
                        "kwargs": {},
                    },
                )
        verify.assert_not_called()
        self.assertFalse(self._logs("failure"))

    # password login switch

    @mute_logger(USERS_LOGGER)
    def test_password_login_page_when_password_login_is_off(self):
        hint = "log in with a code sent by email"
        res = self._password_login("otp_internal", "wrong")
        self.assertNotIn(hint, res.text)
        self._password_login_off()
        res = self._password_login("otp_internal")
        self.assertIn(hint, res.text)
        self.assertFalse(self._session().uid)
        self._password_login("otp_portal")
        self.assertEqual(self._session().uid, self.portal.id)
        # Not while codes cannot be sent.
        self._stop_send_job()
        res = self._password_login("otp_internal", "wrong")
        self.assertNotIn(hint, res.text)

    def test_code_page_while_codes_cannot_be_sent(self):
        self._password_login_off()
        for job in ("stopped", "deleted"):
            with self.subTest(job=job):
                if job == "stopped":
                    self._stop_send_job()
                else:
                    self.send_cron.unlink()
                with (
                    patch.dict(res_users_module._send_job_warned, clear=True),
                    self.assertLogs(USERS_LOGGER, "WARNING") as logs,
                ):
                    res = self._request(EMAIL)
                    self._request(EMAIL)
                # Once an hour, not at every request.
                self.assertEqual(len(logs.output), 1)
                self.assertIn("cannot be sent right now", res.text)
                self.assertFalse(self._logs("send"))

    # on/off switch

    def test_code_page_while_codes_are_off(self):
        self.assertIn(OTP_URL, self.url_open("/web/login").text)
        self._params(enabled=False)
        self.assertNotIn(OTP_URL, self.url_open("/web/login").text)
        res = self.url_open(OTP_URL + "?redirect=/odoo/contacts", allow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertIn("/web/login?redirect=", res.headers["Location"])
        res = self.url_open(
            OTP_URL,
            data={"csrf_token": self._csrf("/web/login"), "login": EMAIL},
            allow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        self.assertFalse(self._logs("send"))

    # identity check

    def test_identity_check_with_a_code(self):
        self.authenticate("otp_internal", PASSWORD)
        methods = self._identity_check()["auth_methods"]
        self.assertIn("password", methods)
        self.assertIn("email_otp", methods)
        with self.mock_mail_gateway():
            recipient = self.make_jsonrpc_request("/web/session/identity/email_otp")
        self.assertEqual(recipient, mask_email(EMAIL))
        code = self._mail_code(self._new_mails)
        with mute_logger("odoo.http"), self.assertRaises(JsonRpcException):
            self._identity_check(type="email_otp", email_otp_code=self._wrong(code))
        self.assertFalse(self._session().get("identity-check-last"))
        self._identity_check(type="email_otp", email_otp_code=code)
        self.assertTrue(self._session().get("identity-check-last"))
        # Without password login, the only method.
        self._password_login_off()
        self.assertEqual(self._identity_check()["auth_methods"], ["email_otp"])

    def test_identity_check_on_a_new_device_takes_one_method(self):
        # Without a second factor, a password or a code is enough.
        self.icp.set_bool("base.session_check_device", True)
        self.authenticate("otp_internal", PASSWORD)
        # The session's first device is trusted: the check comes from another.
        self._identity_check()
        for credential in ({"type": "password", "password": PASSWORD}, "code"):
            new_device = {"User-Agent": f"Browser {credential}"}
            with self.subTest(credential=credential):
                if credential == "code":
                    with self.mock_mail_gateway():
                        self.make_jsonrpc_request(
                            "/web/session/identity/email_otp", headers=new_device
                        )
                    code = self._mail_code(self._new_mails)
                    credential = {"type": "email_otp", "email_otp_code": code}
                res = self.make_jsonrpc_request(
                    "/web/session/identity/check", credential, headers=new_device
                )
                self.assertIsNone(res)

    def test_identity_check_on_a_new_device_keeps_a_second_factor(self):
        self.icp.set_bool("base.session_check_device", True)
        self.authenticate("otp_internal", PASSWORD)
        self._identity_check()
        with self._mfa("totp"):
            res = self.make_jsonrpc_request(
                "/web/session/identity/check",
                {"type": "password", "password": PASSWORD},
                headers={"User-Agent": "Browser totp"},
            )
        self.assertEqual(res, {"mfa": True, "auth_methods": ["totp"]})

    def test_login_page_hides_the_database_manager_when_listing_is_off(self):
        for list_db in (True, False):
            with (
                self.subTest(list_db=list_db),
                patch.dict(config.options, {"list_db": list_db}),
            ):
                html = self.url_open(OTP_URL).text
                self.assertEqual("/web/database/manager" in html, list_db)

    def test_identity_check_says_why_no_code_can_be_sent(self):
        self.authenticate("otp_internal", PASSWORD)
        self._params(enabled=False)
        self.assertNotIn("email_otp", self._identity_check()["auth_methods"])
        self.assertIn("cannot confirm", self._identity_code_error())
        self._params(enabled=True)
        self.user.email = False
        self.assertIn("no email address", self._identity_code_error())
