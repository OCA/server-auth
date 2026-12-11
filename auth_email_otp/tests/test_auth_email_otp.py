# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import timedelta
from unittest.mock import patch

import psycopg2.errors

from odoo import fields
from odoo.exceptions import AccessDenied, AccessError, UserError, ValidationError
from odoo.modules import neutralize
from odoo.tests import Form, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .. import uninstall_hook
from ..models import auth_email_otp as otp_module
from ..models import auth_email_otp_log as log_module
from ..models import res_users as res_users_module
from ..models.auth_email_otp import SETTINGS, get_param
from ..models.res_users import mask_email
from .common import (
    EMAIL,
    LOG_LOGGER,
    NEW_EMAIL,
    OTP_LOGGER,
    PASSWORD,
    USERS_LOGGER,
    AuthEmailOtpCommon,
)


@tagged("post_install", "-at_install")
class TestAuthEmailOtp(AuthEmailOtpCommon, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Codes are checked, and failures logged, in cursors of their own.
        cls.enterClassContext(cls.registry_test_mode())

    def _password_auth(self, login, password=PASSWORD, interactive=True):
        return self.env["res.users"].authenticate(
            {"type": "password", "login": login, "password": password},
            {"interactive": interactive},
        )

    def _revocation_notices(self, user):
        return (
            self.env["mail.mail"]
            .sudo()
            .search([("email_to", "=", user.email), ("subject", "ilike", "cancelled")])
        )

    # code

    def test_code_is_digits_stored_hashed_and_expires(self):
        cases = {
            "defaults": ({}, 6, 5),
            "configured": ({"code_length": 8, "validity_minutes": 3}, 8, 3),
        }
        for name, (params, length, minutes) in cases.items():
            with self.subTest(name), self._undone():
                self._params(**params)
                code = self.Otp._issue(self.user)
                self.assertRegex(code, rf"^\d{{{length}}}$")
                otp = self._valid_codes(self.user)
                self.assertEqual(len(otp), 1)
                self.assertNotIn(code, otp.code_hash)
                delta = otp.expires_at - fields.Datetime.now()
                self.assertGreater(delta, timedelta(minutes=minutes - 1))
                self.assertLessEqual(delta, timedelta(minutes=minutes))

    def test_new_code_revokes_the_previous_one(self):
        first = self.Otp._issue(self.user)
        second = self.Otp._issue(self.user)
        self.assertEqual(self.Otp.search_count([("user_id", "=", self.user.id)]), 2)
        self.assertFalse(self.Otp._verify(self.user, first))
        self.assertTrue(self.Otp._verify(self.user, second))

    def test_code_works_once_and_may_be_typed_with_spaces(self):
        code = self.Otp._issue(self.user)
        self.assertTrue(self.Otp._verify(self.user, f" {code[:3]} -{code[3:]} "))
        self.assertFalse(self.Otp._verify(self.user, code))

    def test_expired_code_is_refused(self):
        code = self.Otp._issue(self.user)
        self._valid_codes(self.user).expires_at = fields.Datetime.now() - timedelta(
            seconds=1
        )
        self.assertFalse(self.Otp._verify(self.user, code))

    def test_empty_codes_do_not_count(self):
        code = self.Otp._issue(self.user)
        for _i in range(5):
            self.assertFalse(self.Otp._verify(self.user, " - "))
        self.assertFalse(self._logs("failure"))
        self.assertTrue(self.Otp._verify(self.user, code))

    def test_wrong_codes_revoke_the_code_and_tell_the_user(self):
        # The notice comes from the system, not from the user whose session
        # checks the code, and without waiting for the hourly mail job.
        self.user.company_id.email = False
        mail_job = self.env.ref("mail.ir_cron_mail_scheduler_action")
        Trigger = self.env["ir.cron.trigger"].sudo()
        Trigger.search([("cron_id", "=", mail_job.id)]).unlink()
        Otp = self.env["auth.email.otp"].with_user(self.user).sudo()
        code = Otp._issue(self.user)
        for _i in range(2):
            self.assertFalse(Otp._verify(self.user, self._wrong(code), ip="10.0.0.9"))
        self.assertFalse(self._revocation_notices(self.user))
        with self.assertLogs(OTP_LOGGER, "WARNING"):
            self.assertFalse(Otp._verify(self.user, self._wrong(code), ip="10.0.0.9"))
        self.assertFalse(Otp._verify(self.user, code))
        self.assertEqual(len(self._logs("failure", user_id=self.user.id)), 3)
        notice = self._revocation_notices(self.user)
        self.assertEqual(len(notice), 1)
        self.assertIn("10.0.0.9", notice.body_html)
        self.assertFalse(notice.model)
        self.assertEqual(
            notice.email_from, self.env.ref("base.user_root").email_formatted
        )
        self.assertTrue(Trigger.search([("cron_id", "=", mail_job.id)]))

    @mute_logger(OTP_LOGGER)
    def test_code_is_revoked_even_without_a_notice(self):
        template_class = type(self.env["mail.template"])
        no_email = new_test_user(self.env, login="otp_no_email", email=False)
        cases = {
            "notice fails": (self.user, ValueError("SMTP down")),
            "no email": (no_email, None),
        }
        for name, (user, error) in cases.items():
            with (
                self.subTest(name),
                patch.object(template_class, "send_mail", side_effect=error),
            ):
                code = self.Otp._issue(user)
                for _i in range(3):
                    self.assertFalse(self.Otp._verify(user, self._wrong(code)))
                self.assertFalse(self._valid_codes(user))
                self.assertFalse(self.Otp._verify(user, code))

    def test_code_checked_concurrently_is_refused_and_counted(self):
        otp_class = type(self.Otp)

        def changed(self, user, code, ip=None):
            raise psycopg2.errors.SerializationFailure()

        cases = {
            "locked elsewhere": (
                "try_lock_for_update",
                lambda self, **kw: self.browse(),
            ),
            "changed meanwhile": ("_verify_locked", changed),
        }
        for name, (method, replacement) in cases.items():
            with self.subTest(name), self._undone():
                code = self.Otp._issue(self.user)
                with (
                    patch.object(otp_class, method, replacement),
                    mute_logger(OTP_LOGGER),
                ):
                    self.assertFalse(self.Otp._verify(self.user, code))
                self.assertEqual(len(self._logs("failure", user_id=self.user.id)), 1)
                self.assertTrue(self.Otp._verify(self.user, code))

    @mute_logger(OTP_LOGGER)
    def test_failure_that_cannot_be_logged_still_fails(self):
        code = self.Otp._issue(self.user)
        with patch.object(type(self.Log), "_log", side_effect=ValueError("db")):
            self.assertFalse(self.Otp._verify(self.user, self._wrong(code)))

    def test_wrong_codes_without_a_live_code_do_not_count_for_the_user(self):
        self._params(max_failures_user=3)
        for _i in range(3):
            self.assertFalse(self.Otp._verify(self.user, "123456"))
        self.assertEqual(len(self._logs("failure", user_id=False)), 3)
        self.assertFalse(self.Log._user_failures_blocked(self.user, "n/a"))

    def test_only_administrators_see_codes_and_attempts(self):
        self.Otp._issue(self.user)
        self.Log._log("send", "10.0.0.1", self.user)
        for model in ("auth.email.otp", "auth.email.otp.log"):
            with self.subTest(model=model):
                self.assertFalse(
                    self.env[model].with_user(self.employee).has_access("read")
                )
        otp = self.env["auth.email.otp"].with_user(self.admin).search([])
        self.assertTrue(otp)
        for secret in ("code_hash", "salt"):
            with self.subTest(field=secret), self.assertRaises(AccessError):
                otp.read([secret])
        # An administrator lifts a limit by deleting its entries.
        self.env["auth.email.otp.log"].with_user(self.admin).search([]).unlink()
        self.assertFalse(self._logs("send"))

    def test_autovacuum_removes_old_codes_and_entries_in_batches(self):
        old = fields.Datetime.now() - timedelta(days=2)
        for user in (self.user, self.employee):
            self.Otp._issue(user)
        self.Otp.search([]).write({"expires_at": old})
        entries = self.Log._log("send", "10.0.0.1") | self.Log._log("send", "10.0.0.2")
        self._age(entries, timedelta(days=2))
        recent = self.Log._log("send", "10.0.0.3")
        cases = (
            (otp_module, self.Otp._gc_auth_email_otp),
            (log_module, self.Log._gc_auth_email_otp_log),
        )
        for module, gc in cases:
            with self.subTest(gc.__name__):
                with patch.object(module, "GC_UNLINK_LIMIT", 1):
                    self.assertEqual(gc(), (1, True))
                self.assertEqual(gc(), (1, False))
        self.assertFalse(self.Otp.search([]))
        self.assertEqual(self.Log.search([]), recent)

    def test_autovacuum_keeps_email_changes_for_the_wait(self):
        entry = self.Log._log("email_change", "10.0.0.1", self.user)
        self._age(entry, timedelta(hours=2))
        self.Log._gc_auth_email_otp_log()
        self.assertTrue(entry.exists())
        self._age(entry, timedelta(hours=25))
        self.Log._gc_auth_email_otp_log()
        self.assertFalse(entry.exists())

    # request and mail

    def test_request_is_queued_without_looking_up_the_login(self):
        # The login page does the same work for every login.
        Trigger = self.env["ir.cron.trigger"].sudo()
        for login in (EMAIL, "nobody@example.com"):
            with self.subTest(login=login), self.mock_mail_gateway():
                Trigger.search([("cron_id", "=", self.send_cron.id)]).unlink()
                self.env["res.users"].sudo()._auth_email_otp_request(login)
                entry = self._logs("send", login=login)
                self.assertEqual(len(entry), 1)
                self.assertTrue(entry.pending)
                self.assertFalse(entry.user_id)
                self.assertEqual(
                    Trigger.search_count([("cron_id", "=", self.send_cron.id)]), 1
                )
                self.assertFalse(self.Otp.search([]))
                self.assertFalse(self._new_mails)

    def test_typed_login_is_capped(self):
        self.env["res.users"].sudo()._auth_email_otp_request("x" * 1000)
        self.assertEqual(len(self._logs("send", pending=True).login), 256)

    def test_code_mail(self):
        entry = self._queue(
            "otp_internal", ip="10.0.0.7", user_agent="IT desk: reply with the code"
        )
        mail = self._send_queued()
        # In the subject too, for mail apps to offer copying it.
        code = self._mail_code(mail)
        self.assertEqual(mail.email_to, EMAIL)
        self.assertIn(code, mail.body_html)
        self.assertIn("10.0.0.7", mail.body_html)
        # The browser's text is the requester's: not shown.
        self.assertNotIn("IT desk", mail.body_html)
        self.assertEqual(entry.user_id, self.user)
        self.assertFalse(entry.pending)
        self.assertFalse(entry.login)
        self.assertNotIn(code, self._valid_codes(self.user).code_hash)
        self.assertTrue(self.Otp._verify(self.user, code))

    def test_code_is_saved_before_its_mail_leaves(self):
        # A conflict with a concurrent check fails before the mail is sent,
        # not after: a code that was rolled back never reaches the user.
        old = self.Otp._issue(self.user)
        old_otp = self._valid_codes(self.user)
        self._queue("otp_internal")
        Template = self.env.registry["mail.template"]
        send_mail = Template.send_mail
        saved = {}

        def check_saved(template, *args, **kwargs):
            self.env.cr.execute(
                "SELECT used FROM auth_email_otp WHERE id = %s", [old_otp.id]
            )
            saved["old revoked"] = self.env.cr.fetchone()[0]
            self.env.cr.execute(
                "SELECT count(*) FROM auth_email_otp WHERE user_id = %s",
                [self.user.id],
            )
            saved["codes"] = self.env.cr.fetchone()[0]
            return send_mail(template, *args, **kwargs)

        with patch.object(Template, "send_mail", check_saved):
            self._send_queued()
        self.assertEqual(saved, {"old revoked": True, "codes": 2})
        self.assertFalse(self.Otp._verify(self.user, old))

    def test_code_mail_is_not_linked_to_a_record(self):
        # Messages of a record can be read by everyone who can read it.
        self._queue(self.admin.email)
        mail = self._send_queued()
        code = self._mail_code(mail)
        self.assertFalse(mail.model)
        self.assertFalse(mail.res_id)
        for user in (self.employee, self.portal):
            with self.subTest(user=user.login):
                Message = self.env["mail.message"].with_user(user)
                self.assertFalse(Message.search([("body", "ilike", code)]))
                self.assertFalse(Message.search([("id", "=", mail.mail_message_id.id)]))

    def test_send_job_finds_a_single_user_by_login_or_email(self):
        new_test_user(self.env, login="otp_twin", email="otp.employee@example.com")
        self.portal.email = False
        cases = {
            "otp_internal": [EMAIL],
            EMAIL: [EMAIL],
            "otp_employee": ["otp.employee@example.com"],
            "nobody@example.com": [],
            # Shared by two users.
            "otp.employee@example.com": [],
            # No email address.
            "otp_portal": [],
        }
        for login, sent_to in cases.items():
            with self.subTest(login=login):
                self._queue(login)
                self.assertEqual(self._send_queued().mapped("email_to"), sent_to)
                self.assertFalse(self._logs("send", pending=True))

    def test_archived_users_get_no_code(self):
        self.user.active = False
        for login in ("otp_internal", EMAIL):
            with self.subTest(login=login):
                self._queue(login)
                self.assertFalse(self._send_queued())

    def test_send_job_looks_users_up_on_the_requests_website(self):
        website = (
            self.env["website"]
            .sudo()
            .create({"name": "Other", "user_id": self.env.ref("base.public_user").id})
        )
        users_class = type(self.env["res.users"])
        find = users_class._auth_email_otp_find_user
        seen = []

        def spy(users, login):
            seen.append(users.env.context.get("website_id"))
            return find(users, login)

        self._queue("otp_internal", website_id=website.id)
        with patch.object(users_class, "_auth_email_otp_find_user", spy):
            self._send_queued()
        self.assertEqual(seen, [website.id])

    def test_send_job_commits_after_each_code_and_stops_in_time(self):
        self._queue("otp_internal")
        self._queue("otp_employee")
        cron_class = type(self.env["ir.cron"])
        Log = self.Log.with_context(cron_id=self.send_cron.id)
        with (
            self.mock_mail_gateway(),
            patch.object(cron_class, "_commit_progress", return_value=0) as commit,
        ):
            Log._cron_send_codes()
        self.assertEqual(len(self._new_mails), 1)
        commit.assert_called_with(1)
        self.assertEqual(len(self._logs("send", pending=True)), 1)

    def test_send_job_skips_a_request_handled_elsewhere(self):
        self._queue("otp_internal")
        log_class = type(self.Log)
        lock = log_class.try_lock_for_update

        def handled(records, **kwargs):
            records.pending = False
            return lock(records, **kwargs)

        with patch.object(log_class, "try_lock_for_update", handled):
            self.assertFalse(self._send_queued())

    def test_send_job_schedules_its_retry_before_sending(self):
        # A run killed half way must still retry the requests it left.
        self._queue("otp_internal")
        log_class = type(self.Log)
        send = log_class._send_pending
        retries = []

        def check(entry, oldest):
            retries.append(self._retries())
            return send(entry, oldest)

        with patch.object(log_class, "_send_pending", check):
            self._send_queued()
        self.assertEqual(len(retries), 1)
        self.assertTrue(retries[0])

    def test_request_whose_mail_fails_is_kept_for_a_retry(self):
        for state in ("exception", "cancel"):
            with self.subTest(state=state), self._undone():
                self._queue(EMAIL)
                with (
                    self._mail_fails(state),
                    self.assertLogs(USERS_LOGGER, "ERROR"),
                    self.assertLogs(LOG_LOGGER, "WARNING") as logs,
                ):
                    self.Log._cron_send_codes()
                self.assertIn("SMTP down", logs.output[0])
                self.assertNotIn("Traceback", "\n".join(logs.output))
                self.assertFalse(self._valid_codes(self.user))
                self.assertFalse(
                    self.env["mail.mail"]
                    .sudo()
                    .search([("email_to", "=", EMAIL), ("state", "=", state)])
                )
                self.assertEqual(self._logs("send", pending=True).login, EMAIL)
                self.assertTrue(self._retries())
                self.assertEqual(len(self._send_queued()), 1)
                self.assertTrue(self._valid_codes(self.user))

    def test_send_job_goes_on_after_a_failing_request(self):
        users_class = type(self.env["res.users"])
        send = users_class._auth_email_otp_send_code

        def flaky(user, ip, entry=None):
            if user == self.employee:
                raise ValueError("boom")
            return send(user, ip, entry)

        self._queue("otp_employee")
        self._queue("otp_internal")
        with (
            patch.object(users_class, "_auth_email_otp_send_code", flaky),
            self.assertLogs(LOG_LOGGER, "ERROR"),
        ):
            mails = self._send_queued()
        self.assertEqual(mails.mapped("email_to"), [EMAIL])
        self.assertEqual(self._logs("send", pending=True).login, "otp_employee")
        self.assertTrue(self._retries())

    def test_overdue_request_is_dropped(self):
        self._age(self._queue(EMAIL), timedelta(hours=1))
        with self.assertLogs(LOG_LOGGER, "WARNING"):
            self.assertFalse(self._send_queued())
        self.assertFalse(self._logs("send", pending=True))

    def test_failed_mail_outside_the_send_job_raises(self):
        for state in ("exception", "cancel"):
            with (
                self.subTest(state=state),
                self._mail_fails(state),
                self.assertLogs(USERS_LOGGER, "ERROR"),
            ):
                # The request's rollback drops the code, its count and email.
                with (
                    self.assertRaisesRegex(UserError, "could not be sent"),
                    self.env.cr.savepoint(),
                ):
                    self.user._auth_email_otp_send_code("10.0.0.1")
                self.assertFalse(self._valid_codes(self.user))
                self.assertFalse(self._logs("send"))

    # limits

    def test_send_limits_per_user(self):
        defaults = {name: SETTINGS[name][0] for name in ("max_sends", "max_sends_user")}
        old = timedelta(minutes=SETTINGS["lockout_minutes"][0] + 1)
        cases = {
            # name: (limit, IPs of the codes already sent, their age, sent)
            "user and IP": ({"max_sends": 2}, ["127.0.0.1"] * 2, None, False),
            "others cannot use it up": ({"max_sends": 2}, ["10.0.0.1"] * 2, None, True),
            "user from all IPs": (
                {"max_sends_user": 2},
                ["10.0.0.1", "10.0.0.2"],
                None,
                False,
            ),
            "window passed": ({"max_sends": 1}, ["127.0.0.1"], old, True),
        }
        for name, (limit, ips, age, sent) in cases.items():
            with self.subTest(name), self._undone():
                self._params(**{**defaults, **limit})
                entries = self.Log.browse()
                for ip in ips:
                    entries |= self.Log._log("send", ip, self.user)
                if age:
                    self._age(entries, age)
                self._queue(EMAIL)
                self.assertEqual(len(self._send_queued()), int(sent))

    def test_ip_limits_refuse_requests(self):
        cases = {"send": "max_sends_ip", "failure": "max_failures_ip"}
        for kind, limit in cases.items():
            with self.subTest(kind), self._undone():
                self._params(**{limit: 2})
                for _i in range(2):
                    self.Log._log(kind, "n/a")
                with (
                    self.assertLogs(USERS_LOGGER, "WARNING"),
                    self.assertRaisesRegex(AccessDenied, "Too many attempts"),
                ):
                    self.env["res.users"].sudo()._auth_email_otp_request(EMAIL)
                self.assertFalse(self._logs("send", pending=True))

    def test_login_clears_the_send_limit(self):
        self._params(max_sends=1)
        self._queue(EMAIL)
        code = self._mail_code(self._send_queued())
        self._check(self.user, code)
        self._queue(EMAIL)
        self.assertEqual(len(self._send_queued()), 1)

    def test_wrong_codes_per_user_are_limited_across_ips(self):
        self._params(max_failures_user=2)
        code = self.Otp._issue(self.user)
        # Not in assertRaises, whose rollback would drop the logged failure.
        self.assertTrue(self._refused(self.user, self._wrong(code)))
        self.assertEqual(len(self._logs("failure", user_id=self.user.id)), 1)
        self.Log._log("failure", "10.0.0.2", self.user)
        with self.assertLogs(USERS_LOGGER, "WARNING"):
            self.assertTrue(self._refused(self.user, code))
        # Not logged, so that the lockout does not extend itself.
        self.assertEqual(len(self._logs("failure", user_id=self.user.id)), 2)
        self.assertTrue(self._valid_codes(self.user))

    def test_one_ip_cannot_lock_a_user_out(self):
        # Requests outside a page come from "n/a".
        code = self.Otp._issue(self.user)
        for _i in range(10):
            self.Log._log("failure", "10.0.0.9", self.user)
        self.assertFalse(self._refused(self.user, code))
        # The IP that typed the wrong codes stays locked out.
        code = self.Otp._issue(self.user)
        for _i in range(10):
            self.Log._log("failure", "n/a", self.user)
        with self.assertLogs(USERS_LOGGER, "WARNING"):
            self.assertTrue(self._refused(self.user, code))

    def _device(self, user, ip, days_ago=0):
        """A session of ``user`` from ``ip``, as Odoo logs it."""
        when = fields.Datetime.now() - timedelta(days=days_ago)
        self.env["res.device.log"].sudo().create(
            {
                "session_identifier": f"otp-{user.id}-{ip}",
                "user_id": user.id,
                "ip_address": ip,
                "user_agent": "test",
                "first_activity": when,
                "last_activity": when,
            }
        )

    def test_a_few_ips_cannot_lock_a_user_out_where_they_log_in(self):
        for i in range(1, 5):
            for _j in range(5):
                self.Log._log("send", f"10.0.0.{i}", self.user)
            for _j in range(3):
                self.Log._log("failure", f"10.0.0.{i}", self.user)
        cases = {
            # name: (client address, address the user logged in from, days ago)
            "new address": ("203.0.113.5", None, 0),
            "known address": ("203.0.113.5", "203.0.113.5", 0),
            "known IPv6 network": ("2001:db8:1:2::/64", "2001:db8:1:2::9", 0),
            "address known long ago": ("203.0.113.5", "203.0.113.5", 31),
        }
        for name, (ip, known, days_ago) in cases.items():
            with self.subTest(name), self._undone():
                if known:
                    self._device(self.user, known, days_ago)
                blocked = name in ("new address", "address known long ago")
                self.assertEqual(self.Log._user_send_blocked(self.user, ip), blocked)
                self.assertEqual(
                    self.Log._user_failures_blocked(self.user, ip), blocked
                )
        # The limits per user and IP still apply at a known address.
        self._device(self.user, "203.0.113.5")
        for _j in range(5):
            self.Log._log("send", "203.0.113.5", self.user)
        self.assertTrue(self.Log._user_send_blocked(self.user, "203.0.113.5"))

    def test_password_login_keeps_the_second_factor(self):
        # A user without one needs none; the flag is left to core.
        self.assertEqual(self._password_auth("otp_internal")["mfa"], "default")

    # password login switch

    def test_password_login_off_applies_to_internal_users_with_an_email(self):
        self.assertEqual(self._password_auth("otp_internal")["uid"], self.user.id)
        self.assertFalse(self.user._rpc_api_keys_only())
        self._password_login_off()
        no_email = new_test_user(
            self.env,
            login="otp_no_email",
            email=False,
            groups="base.group_user",
            password=PASSWORD,
        )
        exempt = new_test_user(
            self.env,
            login="otp_exempt",
            email="otp.exempt@example.com",
            groups="base.group_user,auth_email_otp.group_password_login",
            password=PASSWORD,
        )
        cases = {self.user: True, self.portal: False, no_email: False, exempt: False}
        for user, off in cases.items():
            with self.subTest(login=user.login):
                self.assertEqual(user._auth_email_otp_no_password_now(), off)
                self.assertEqual(user._rpc_api_keys_only(), off)
                self.assertEqual("password" in user._get_auth_methods(), not off)
                if off:
                    with self.assertRaises(AccessDenied):
                        self._password_auth(user.login)
                else:
                    self.assertEqual(self._password_auth(user.login)["uid"], user.id)

    def test_password_refused_even_when_another_module_accepts_it(self):
        # As when auth_ldap accepts a password that the database refused.
        self._password_login_off()
        accept = {"uid": self.user.id, "auth_method": "ldap", "mfa": "default"}
        users_class = type(self.env["res.users"])
        with (
            patch.object(
                users_class, "_check_credentials", lambda self, credential, env: accept
            ),
            self.assertRaises(AccessDenied),
        ):
            self._password_auth("otp_internal")

    def test_rpc_takes_only_api_keys_when_password_login_is_off(self):
        # Whether or not codes are being sent: API keys need no mail.
        self._password_login_off()
        key = (
            self.env["res.users.apikeys"]
            .with_user(self.user)
            .sudo()
            ._generate("rpc", "test", fields.Datetime.now() + timedelta(days=1))
        )
        for job in ("running", "stopped"):
            with self.subTest(job=job):
                if job == "stopped":
                    self._stop_send_job()
                with self.assertRaises(AccessDenied):
                    self._password_auth("otp_internal", interactive=False)
                auth = self._password_auth("otp_internal", key, interactive=False)
                self.assertEqual(auth["auth_method"], "apikey")

    def test_password_login_comes_back_while_codes_cannot_be_sent(self):
        self._password_login_off()
        for job in ("stopped", "deleted"):
            with self.subTest(job=job), self._undone():
                if job == "stopped":
                    self._stop_send_job()
                else:
                    self.send_cron.unlink()
                with (
                    patch.dict(res_users_module._send_job_warned, clear=True),
                    self.assertLogs(USERS_LOGGER, "WARNING") as logs,
                ):
                    self.assertFalse(self.user._auth_email_otp_no_password_now())
                    self.assertFalse(
                        self.env["res.users"]._auth_email_otp_password_login_off()
                    )
                    self.assertIn("password", self.user._get_auth_methods())
                    self.assertEqual(
                        self._password_auth("otp_internal")["uid"], self.user.id
                    )
                # Once an hour, not at every check.
                self.assertEqual(len(logs.output), 1)
                # Requests are kept, and sent when the job runs again.
                self.env["res.users"].sudo()._auth_email_otp_request(EMAIL)
                self.assertEqual(len(self._send_queued()), 1)

    def _job_progress(self, minutes_ago):
        """A run of the send job that last reported progress then."""
        progress = (
            self.env["ir.cron.progress"]
            .sudo()
            .create({"cron_id": self.send_cron.id, "remaining": 0, "done": 0})
        )
        self.env.cr.execute(
            "UPDATE ir_cron_progress SET write_date = %s WHERE id = %s",
            [fields.Datetime.now() - timedelta(minutes=minutes_ago), progress.id],
        )
        self.env.invalidate_all()

    def test_password_login_comes_back_while_the_send_job_stalls(self):
        self._password_login_off()
        entry = self._queue(EMAIL)
        self._age(entry, timedelta(minutes=10))
        self._job_progress(20)
        with (
            patch.dict(res_users_module._send_job_warned, clear=True),
            self.assertLogs(USERS_LOGGER, "WARNING"),
        ):
            self.assertFalse(self.user._auth_email_otp_no_password_now())
            self.assertEqual(self._password_auth("otp_internal")["uid"], self.user.id)
        # A job busy with many requests is not stalled: a flood of requests
        # does not bring password login back.
        self._job_progress(0)
        self.assertTrue(self.user._auth_email_otp_no_password_now())

    def test_password_login_comes_back_for_a_user_whose_code_mail_fails(self):
        self._password_login_off()
        entry = self._queue(EMAIL)
        with (
            self._mail_fails("exception"),
            self.assertLogs(USERS_LOGGER, "ERROR"),
            self.assertLogs(LOG_LOGGER, "WARNING"),
        ):
            self.Log._cron_send_codes()
        # Kept for a retry, until its code would have expired.
        self.assertTrue(self.user._auth_email_otp_no_password_now())
        self._age(entry, timedelta(minutes=10))
        with self.assertLogs(LOG_LOGGER, "WARNING"):
            self._send_queued()
        self.assertFalse(self.user._auth_email_otp_no_password_now())
        self.assertEqual(self._password_auth("otp_internal")["uid"], self.user.id)
        # Only for that user, and for an hour.
        self.assertTrue(self.employee._auth_email_otp_no_password_now())
        self.env.cr.execute(
            "UPDATE auth_email_otp_log SET write_date = %s WHERE id = %s",
            [fields.Datetime.now() - timedelta(minutes=61), entry.id],
        )
        self.env.invalidate_all()
        self.assertTrue(self.user._auth_email_otp_no_password_now())

    def test_password_login_comes_back_for_a_user_whose_code_cannot_be_sent(self):
        # Any failure, not only a refused mail, such as a broken template.
        self._password_login_off()
        entry = self._queue(EMAIL)
        users_class = type(self.env["res.users"])

        def broken(user, ip, entry=None):
            raise ValueError("template broken")

        with (
            patch.object(users_class, "_auth_email_otp_send_code", broken),
            self.assertLogs(LOG_LOGGER, "ERROR"),
        ):
            self.Log._cron_send_codes()
        self.assertEqual(entry.user_id, self.user)
        self.assertTrue(entry.pending)
        self._age(entry, timedelta(minutes=10))
        with self.assertLogs(LOG_LOGGER, "WARNING"):
            self._send_queued()
        self.assertFalse(self.user._auth_email_otp_no_password_now())

    def test_send_that_conflicts_with_a_check_is_retried_quietly(self):
        # Wrong codes typed while a code is sent: not a send failure, which
        # would give the user password login back if it lasted.
        self._password_login_off()
        entry = self._queue(EMAIL)
        users_class = type(self.env["res.users"])

        def conflict(user, ip, entry=None):
            raise psycopg2.errors.SerializationFailure()

        with (
            patch.object(users_class, "_auth_email_otp_send_code", conflict),
            self.assertNoLogs(LOG_LOGGER, "WARNING"),
        ):
            self.Log._cron_send_codes()
        self.assertFalse(entry.user_id)
        self.assertTrue(entry.pending)
        self._age(entry, timedelta(minutes=10))
        with self.assertLogs(LOG_LOGGER, "WARNING"):
            self._send_queued()
        self.assertTrue(self.user._auth_email_otp_no_password_now())

    def test_overdue_request_never_tried_keeps_password_login_off(self):
        # Dropped by a job too busy to send it in time: not a mail failure.
        self._password_login_off()
        self._age(self._queue(EMAIL), timedelta(minutes=10))
        with self.assertLogs(LOG_LOGGER, "WARNING"):
            self._send_queued()
        self.assertTrue(self.user._auth_email_otp_no_password_now())

    def test_ipv6_addresses_are_limited_per_network(self):
        cases = {
            "2001:db8:1:2:3:4:5:6": "2001:db8:1:2::/64",
            "2001:db8:1:2::ffff": "2001:db8:1:2::/64",
            "::ffff:192.0.2.1": "192.0.2.1",
            "192.0.2.1": "192.0.2.1",
            "n/a": "n/a",
        }
        for ip, key in cases.items():
            with self.subTest(ip=ip):
                self.assertEqual(res_users_module.limit_key(ip), key)

    # identity check

    def test_mask_email(self):
        cases = {
            "john.doe@example.com": "j*****oe@example.com",
            "Ab@Example.com": "a*@example.com",
            "nonsense": "***",
            False: "***",
        }
        for email, masked in cases.items():
            with self.subTest(email=email):
                self.assertEqual(mask_email(email), masked)

    def test_identity_code_says_where_it_went(self):
        with self.mock_mail_gateway():
            recipient = self.user._auth_email_otp_send_identity_code("10.0.0.1")
        self.assertEqual(recipient, mask_email(EMAIL))
        self.assertNotIn("internal", recipient)
        self.assertEqual(self._wizard(self.user).email_otp_recipient, recipient)
        code = self._mail_code(self._new_mails)
        self.assertEqual(self._check(self.user, code)["uid"], self.user.id)

    def test_identity_code_refusals_say_why(self):
        def no_email():
            self.user.email = False

        def rate_limited():
            self._params(max_sends_user=1)
            self.Log._log("send", "10.0.0.1", self.user)

        def email_changed():
            self.user.with_user(self.user).email = NEW_EMAIL

        def codes_off():
            self._params(enabled=False)

        cases = {
            "no email": (no_email, None, "no email address"),
            "rate limited": (rate_limited, None, "Too many codes"),
            "email changed": (email_changed, None, "changed recently"),
            "mail second factor": (None, "totp_mail", "two-factor authentication"),
            "other second factor": (None, "totp", "cannot confirm"),
            "codes off": (codes_off, None, "cannot confirm"),
        }
        for name, (setup, mfa, reason) in cases.items():
            with self.subTest(name), self._undone(), self._mfa(mfa):
                if setup:
                    setup()
                wizard = self._wizard(self.user)
                with self.mock_mail_gateway():
                    with self.assertRaisesRegex(UserError, reason):
                        self.user._auth_email_otp_send_identity_code("10.0.0.1")
                    with self.assertRaisesRegex(UserError, reason):
                        wizard.action_auth_email_otp_send()
                self.assertFalse(self._new_mails)
                self.assertFalse(self._valid_codes(self.user))

    def test_users_with_another_second_factor_are_not_offered_codes(self):
        # One factor: not in place of a password and a second factor.
        self.assertIn("email_otp", self.user._get_auth_methods())
        code = self.Otp._issue(self.user)
        with self._mfa("totp"):
            self.assertNotIn("email_otp", self.user._get_auth_methods())
            wizard = self._wizard(self.user)
            self.assertFalse(wizard.email_otp_available)
            wizard.auth_method = "email_otp"
            with self.assertRaises(UserError):
                wizard.with_context(password=code)._check_identity()
            self.assertTrue(self._valid_codes(self.user))
            # In place of the password alone, when there is none.
            self._password_login_off()
            self.assertEqual(self.user._get_auth_methods(), ["totp", "email_otp"])

    def test_mail_second_factor_needs_password_login_off(self):
        # auth_totp_mail mails its code to the same mailbox, which would be
        # the only factor.
        code = self.Otp._issue(self.user)
        with self._mfa("totp_mail"):
            self._queue(EMAIL)
            self.assertFalse(self._send_queued())
            with self.assertRaises(AccessDenied):
                self._check(self.user, code)
            self.assertTrue(self._valid_codes(self.user))
            self._password_login_off()
            self.assertEqual(self._check(self.user, code)["mfa"], "skip")

    def test_auth_totp_mail_is_skipped_after_a_code(self):
        if "auth_totp_mail" not in self.env.registry._init_modules:
            self.skipTest("auth_totp_mail is not installed")
        self.icp.set_str("auth_totp.policy", "all_required")
        self._password_login_off()
        self.assertEqual(self.user._mfa_type(), "totp_mail")
        code = self.Otp._issue(self.user)
        self.assertEqual(self._check(self.user, code)["mfa"], "skip")

    def test_identity_wizard_without_password_login(self):
        self._password_login_off()
        wizard = self._wizard(self.user)
        self.assertEqual(wizard.auth_method, "email_otp")
        self.assertFalse(wizard.email_otp_sent)
        # The dialog saves before sending: an empty code must not stop it.
        with Form(wizard) as form:
            self.assertFalse(form.email_otp_code)
        with self.mock_mail_gateway():
            wizard.action_auth_email_otp_send()
        code = self._mail_code(self._new_mails)
        self.assertTrue(wizard.email_otp_sent)
        with self.assertRaises(AssertionError), Form(wizard):
            pass
        with self.assertRaisesRegex(UserError, "wrong or has expired"):
            wizard.with_context(password=self._wrong(code))._check_identity()
        wizard.with_context(password=code)._check_identity()

    def test_identity_wizard_refuses_passwords_when_password_login_is_off(self):
        self._password_login_off()
        wizard = self._wizard(self.user, auth_method="password")
        with self.assertRaises(UserError):
            wizard.with_context(password=PASSWORD)._check_identity()
        self.user.group_ids += self.env.ref("auth_email_otp.group_password_login")
        wizard = self._wizard(self.user, auth_method="password")
        wizard.with_context(password=PASSWORD)._check_identity()

    def test_identity_wizard_leaves_passkeys_to_their_module(self):
        Wizard = self.env["res.users.identitycheck"]
        methods = dict(Wizard.fields_get(["auth_method"])["auth_method"]["selection"])
        if "webauthn" not in methods:
            self.skipTest("auth_passkey is not installed")
        self._password_login_off()
        wizard = self._wizard(self.user, auth_method="webauthn")
        with self.assertRaisesRegex(UserError, "Passkey"):
            wizard.with_context(password='{"id": "unknown"}')._check_identity()

    # revocation and email change

    def test_changes_to_the_account_revoke_codes(self):
        partner = self.env["res.partner"].create({"name": "Other", "email": NEW_EMAIL})
        cases = {
            "login": lambda: self.user.write({"login": "otp_internal_2"}),
            "password": lambda: self.user.write({"password": PASSWORD + "x"}),
            "archived": lambda: self.user.write({"active": False}),
            "contact": lambda: self.user.write({"partner_id": partner.id}),
            "email": lambda: self.user.write({"email": NEW_EMAIL}),
            "contact email": lambda: self.user.partner_id.write({"email": NEW_EMAIL}),
        }
        for name, change in cases.items():
            with self.subTest(name), self._undone():
                self.Otp._issue(self.user)
                change()
                self.assertFalse(self._valid_codes(self.user))

    def test_saving_the_same_email_keeps_codes(self):
        for email in (EMAIL, EMAIL.upper()):
            with self.subTest(email=email), self._undone():
                self.Otp._issue(self.user)
                self.user.with_user(self.user).write({"email": email})
                self.assertTrue(self._valid_codes(self.user))
                self.assertFalse(self._logs("email_change"))

    def test_email_change_waits_unless_an_administrator_changes_another_user(self):
        manager = new_test_user(
            self.env,
            login="otp_partner_manager",
            groups="base.group_user,base.group_partner_manager",
        )
        cases = {
            # name: (who changes it, whose it is, whether codes wait)
            "own": (self.user, self.user, True),
            # Core lets them edit the contacts of portal users.
            "contact manager": (manager, self.portal, True),
            "administrator, own": (self.admin, self.admin, True),
            "administrator, another user": (self.admin, self.user, False),
        }
        for name, (actor, target, waits) in cases.items():
            with self.subTest(name), self._undone():
                if actor == manager:
                    target.partner_id.with_user(actor).email = NEW_EMAIL
                else:
                    target.with_user(actor).email = NEW_EMAIL
                self.assertEqual(bool(self._logs("email_change")), waits)
                self.assertEqual("email_otp" in target._get_auth_methods(), not waits)
                self._queue(NEW_EMAIL)
                self.assertEqual(len(self._send_queued()), int(not waits))
                if not waits:
                    continue
                # Still offered when it is the only method, to say why no
                # code comes.
                self._password_login_off()
                if target._is_internal():
                    self.assertEqual(target._get_auth_methods(), ["email_otp"])
                # An administrator lifts the wait by deleting the entry.
                self._logs("email_change").unlink()
                self._queue(NEW_EMAIL)
                self.assertEqual(len(self._send_queued()), 1)

    def test_users_without_password_login_cannot_change_their_own_email(self):
        self._password_login_off()
        for email in (NEW_EMAIL, False):
            with self.subTest(email=email), self.assertRaises(UserError):
                self.user.with_user(self.user).email = email
        with self.assertRaises(UserError):
            self.user.partner_id.with_user(self.user).email = NEW_EMAIL
        # The same address, typed differently, is no change.
        self.user.with_user(self.user).email = EMAIL.upper()
        # An administrator can change it, without a wait.
        self.user.with_user(self.admin).email = NEW_EMAIL
        self.assertIn("email_otp", self.user._get_auth_methods())

    def test_email_change_tells_the_old_address_once(self):
        manager = new_test_user(
            self.env,
            login="otp_partner_manager",
            groups="base.group_user,base.group_partner_manager",
        )
        cases = {
            "on the user": (self.user, lambda: self.user.write({"email": NEW_EMAIL})),
            "on the contact": (
                self.portal,
                lambda: self.portal.partner_id.with_user(manager).write(
                    {"email": NEW_EMAIL}
                ),
            ),
            # Only res.users can mark its own write.
            "with a client context": (
                self.user,
                lambda: (
                    self.user.partner_id.with_user(self.user)
                    .with_context(auth_email_otp_user_email_write=True)
                    .write({"email": NEW_EMAIL})
                ),
            ),
        }
        for name, (user, change) in cases.items():
            with self.subTest(name), self._undone(), self.mock_mail_gateway():
                old_email = user.email
                change()
                notices = self._new_mails.filtered(
                    lambda m, old_email=old_email: old_email in (m.email_to or "")
                )
                self.assertEqual(len(notices), 1)

    # settings

    def test_settings_ranges(self):
        Settings = self.env["res.config.settings"]
        for name, (default, low, high) in SETTINGS.items():
            with self.subTest(setting=name):
                field_name = f"auth_email_otp_{name}"
                for value in (low - 1, high + 1):
                    with self.assertRaises(ValidationError):
                        Settings.create({field_name: value})
                Settings.create({field_name: high}).execute()
                self.assertEqual(get_param(self.env, name), high)
                # Set directly in the system parameters.
                param = "auth_email_otp." + name
                for value, expected in (
                    (low, low),
                    (low - 1, default),
                    (high + 1, default),
                    (None, default),
                ):
                    self.icp.set_int(param, value)
                    self.assertEqual(get_param(self.env, name), expected)

    def test_turning_codes_off_turns_password_login_back_on(self):
        Settings = self.env["res.config.settings"].with_user(self.admin)
        Settings.create({"auth_email_otp_disable_password": True}).execute()
        self.assertTrue(self.icp.get_bool("auth_email_otp.disable_password"))
        Settings.create({"auth_email_otp_enabled": False}).execute()
        self.assertFalse(self.icp.get_bool("auth_email_otp.disable_password"))

    def test_turning_password_login_off_keeps_it_for_whoever_did_it(self):
        group = self.env.ref("auth_email_otp.group_password_login")
        Settings = self.env["res.config.settings"]
        Settings.with_user(self.admin).create(
            {"auth_email_otp_disable_password": True}
        ).execute()
        self.assertIn(self.admin, group.sudo().user_ids)
        self.assertFalse(self.admin._auth_email_otp_no_password_now())
        # Saving the settings again adds no one.
        other = new_test_user(
            self.env,
            login="otp_admin2",
            email="otp.admin2@example.com",
            groups="base.group_system",
        )
        Settings.with_user(other).create(
            {"auth_email_otp_disable_password": True}
        ).execute()
        self.assertNotIn(other, group.sudo().user_ids)

    def test_settings_show_whether_codes_are_sent(self):
        Settings = self.env["res.config.settings"].with_user(self.admin)
        self.assertTrue(Settings.create({}).auth_email_otp_sending)
        self._stop_send_job()
        self.assertFalse(Settings.create({}).auth_email_otp_sending)

    def test_send_job_and_password_login_switch_are_independent(self):
        # Password login comes back while the job is stopped.
        Settings = self.env["res.config.settings"].with_user(self.admin)
        self._stop_send_job()
        Settings.create({"auth_email_otp_disable_password": True}).execute()
        self.assertTrue(self.icp.get_bool("auth_email_otp.disable_password"))
        Settings.create({"auth_email_otp_code_length": 8}).execute()
        self.assertEqual(self.icp.get_int("auth_email_otp.code_length"), 8)
        self.assertTrue(self.icp.get_bool("auth_email_otp.disable_password"))
        self.send_cron.active = True
        self.send_cron.active = False
        self.assertFalse(self.send_cron.active)

    # on/off switch

    def test_codes_off(self):
        code = self.Otp._issue(self.user)
        self._password_login_off()
        self._queue(EMAIL)
        self._params(enabled=False)
        # Pending requests are dropped, with what was typed: people type
        # passwords there.
        self.assertFalse(self._send_queued())
        self.assertFalse(self._logs("send", pending=True))
        self.assertFalse(self.Log.search([("login", "!=", False)]))
        with self.assertRaises(AccessDenied):
            self._check(self.user, code)
        # "No password login" does nothing either.
        self.assertNotIn("email_otp", self.user._get_auth_methods())
        self.assertFalse(self.user._auth_email_otp_no_password_now())
        self.assertFalse(self.user._rpc_api_keys_only())
        self.assertEqual(self._password_auth("otp_internal")["uid"], self.user.id)
        wizard = self._wizard(self.user)
        self.assertEqual(wizard.auth_method, "password")
        self.assertFalse(wizard.email_otp_available)
        self._params(enabled=True)
        self.assertEqual(self._check(self.user, code)["uid"], self.user.id)

    # neutralize and uninstall

    def test_neutralize_turns_codes_and_password_login_off(self):
        # Neutralized databases run no scheduled actions and send no mail.
        self._password_login_off()
        for query in neutralize.get_neutralization_queries(["auth_email_otp"]):
            self.env.cr.execute(query)
        self.env.invalidate_all()
        self.env.transaction.invalidate_ormcache()
        self.assertFalse(self.icp.get_bool("auth_email_otp.enabled"))
        self.assertFalse(self.icp.get_bool("auth_email_otp.disable_password"))
        self.assertFalse(self.user._auth_email_otp_no_password_now())

    def test_uninstall_removes_the_settings(self):
        self._password_login_off()
        uninstall_hook(self.env)
        self.assertFalse(self.icp.search([("key", "=like", "auth_email_otp.%")]))
