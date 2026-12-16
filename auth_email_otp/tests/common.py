# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import re
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user

from odoo.addons.mail.tests.common import MockEmail

OTP_URL = "/web/login/email_otp"
# Strong enough for password policy modules installed in the same database.
PASSWORD = "Otp-Test-Passw0rd!2026"
EMAIL = "otp.internal@example.com"
NEW_EMAIL = "otp.new@example.com"
OTP_LOGGER = "odoo.addons.auth_email_otp.models.auth_email_otp"
LOG_LOGGER = "odoo.addons.auth_email_otp.models.auth_email_otp_log"
USERS_LOGGER = "odoo.addons.auth_email_otp.models.res_users"


class AuthEmailOtpCommon(MockEmail):
    """Users, settings and helpers shared by the model and page tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env,
            login="otp_internal",
            email=EMAIL,
            groups="base.group_user",
            password=PASSWORD,
        )
        cls.portal = new_test_user(
            cls.env,
            login="otp_portal",
            email="otp.portal@example.com",
            groups="base.group_portal",
            password=PASSWORD,
        )
        cls.employee = new_test_user(
            cls.env,
            login="otp_employee",
            email="otp.employee@example.com",
            groups="base.group_user",
            password=PASSWORD,
        )
        cls.admin = new_test_user(
            cls.env,
            login="otp_admin",
            email="otp.admin@example.com",
            groups="base.group_system",
            password=PASSWORD,
        )
        cls.icp = cls.env["ir.config_parameter"].sudo()
        # Odoo's own in-memory login cooldown would mask the module's limits.
        cls.icp.set_int("base.login_cooldown_after", 0)
        cls.icp.set_bool("auth_email_otp.enabled", True)
        cls.Log = cls.env["auth.email.otp.log"].sudo()
        cls.Otp = cls.env["auth.email.otp"].sudo()
        cls.send_cron = cls.env.ref("auth_email_otp.ir_cron_auth_email_otp_send")

    # settings

    def _params(self, **values):
        for name, value in values.items():
            key = "auth_email_otp." + name
            if isinstance(value, bool):
                self.icp.set_bool(key, value)
            else:
                self.icp.set_int(key, value)

    def _password_login_off(self):
        self._params(disable_password=True)

    def _stop_send_job(self):
        """As Odoo does to a failing scheduled action: without any check."""
        self.env.cr.execute(
            "UPDATE ir_cron SET active = false WHERE id = %s", [self.send_cron.id]
        )
        self.env.invalidate_all()

    # codes and log

    @staticmethod
    def _wrong(code):
        """A code of the same length with every digit different."""
        return "".join(str((int(digit) + 1) % 10) for digit in code)

    def _valid_codes(self, user):
        return self.Otp._get_valid(user)

    def _logs(self, kind, **domain):
        return self.Log.search(
            [("kind", "=", kind), *((name, "=", v) for name, v in domain.items())]
        )

    def _age(self, records, delta):
        """Move the creation date of log ``records`` back by ``delta``."""
        self.env.cr.execute(
            "UPDATE auth_email_otp_log SET create_date = %s WHERE id IN %s",
            [fields.Datetime.now() - delta, tuple(records.ids)],
        )
        self.env.invalidate_all()

    def _queue(self, login, ip="127.0.0.1", **values):
        """A code request, as the login page stores it."""
        return self.Log._log("send", ip, login=login, pending=True, **values)

    def _send_queued(self):
        """Run the send job: the mails it created."""
        with self.mock_mail_gateway():
            self.env.invalidate_all()
            self.Log._cron_send_codes()
        return self._new_mails

    def _mail_code(self, mails):
        self.assertEqual(len(mails), 1)
        return re.match(r"(\d+) is your login code$", mails.subject).group(1)

    def _retries(self):
        return (
            self.env["ir.cron.trigger"]
            .sudo()
            .search_count(
                [
                    ("cron_id", "=", self.send_cron.id),
                    ("call_at", ">", fields.Datetime.now() + timedelta(seconds=30)),
                ]
            )
        )

    def _check(self, user, code):
        """Check ``code`` as ``user``, as login and identity checks do."""
        return (
            self.env["res.users"]
            .with_user(user)
            ._check_credentials(
                {"type": "email_otp", "email_otp_code": code}, {"interactive": True}
            )
        )

    def _refused(self, user, code):
        try:
            self._check(user, code)
        except AccessDenied:
            return True
        return False

    def _wizard(self, user, **values):
        # Created as @check_identity does.
        return self.env["res.users.identitycheck"].with_user(user).sudo().create(values)

    # patches

    @contextmanager
    def _undone(self):
        """Undo the database changes made inside: isolates subtests."""
        with self.env.cr.savepoint() as savepoint:
            yield
            savepoint.close(rollback=True)
        self.env.invalidate_all()

    @contextmanager
    def _mfa(self, mfa_type):
        """Users have the second factor ``mfa_type``."""
        users_class = type(self.env["res.users"])
        with patch.object(users_class, "_mfa_type", lambda self: mfa_type):
            yield

    @contextmanager
    def _mail_fails(self, state):
        """Emails end in ``state`` (exception or cancel) when sent."""
        mail_class = type(self.env["mail.mail"])

        def send(mails, **kwargs):
            mails.write({"state": state, "failure_reason": "SMTP down"})

        with patch.object(mail_class, "send", send):
            yield
