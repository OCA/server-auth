# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hmac
import ipaddress
import logging
import re
import secrets
from datetime import timedelta

import psycopg2.errors

from odoo import SUPERUSER_ID, api, fields, models
from odoo.tools import misc
from odoo.tools.constants import GC_UNLINK_LIMIT

_logger = logging.getLogger(__name__)

PARAM_PREFIX = "auth_email_otp."
# Integer settings: default, lowest and highest value. A value outside the
# range, set directly in the system parameters, falls back to the default.
SETTINGS = {
    "validity_minutes": (5, 1, 1440),
    "code_length": (6, 6, 10),
    "max_failures": (3, 1, 10000),
    "max_failures_ip": (20, 1, 10000),
    "max_failures_user": (10, 1, 10000),
    "max_sends": (5, 1, 10000),
    "max_sends_ip": (20, 1, 10000),
    "max_sends_user": (20, 1, 10000),
    "lockout_minutes": (15, 1, 10080),
}
SEND_CRON = "auth_email_otp.ir_cron_auth_email_otp_send"


# The policy is in methods of auth.email.otp, which other modules can
# override; these functions are shortcuts to them.


def enabled(env):
    """Whether email codes are turned on."""
    return env["auth.email.otp"]._enabled()


def password_login_off(env):
    """Whether "No password login for internal users" is turned on."""
    return env["auth.email.otp"]._password_login_off()


def send_job(env):
    """The scheduled action that sends codes, if it was not deleted."""
    return env["auth.email.otp"]._send_job()


def sending_codes(env):
    """Whether codes are being sent."""
    return env["auth.email.otp"]._sending_codes()


def get_param(env, name):
    """An integer setting, or its default when unset or out of range."""
    return env["auth.email.otp"]._get_param(name)


def normalize_code(code):
    """The code as typed, without spaces or dashes."""
    return re.sub(r"[\s-]", "", code or "")


def limit_key(ip):
    """``ip``, or its /64 network for IPv6: one host usually has a whole one."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 4:
        return ip
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((address, 64), strict=False))


class CodeNotSent(Exception):
    """A queued code for ``user`` could not be sent: the request can be
    retried, and gives the user password login back if it never is."""

    def __init__(self, reason, user):
        super().__init__(reason)
        self.user = user


class MailSendFailed(CodeNotSent):
    """The mail server refused a code email."""


class AuthEmailOtp(models.Model):
    _name = "auth.email.otp"
    _description = "Email login code"
    _order = "id desc"

    user_id = fields.Many2one(
        "res.users", required=True, index=True, ondelete="cascade", readonly=True
    )
    salt = fields.Char(required=True, readonly=True, groups=fields.NO_ACCESS)
    code_hash = fields.Char(required=True, readonly=True, groups=fields.NO_ACCESS)
    expires_at = fields.Datetime(required=True, index=True, readonly=True)
    failures = fields.Integer(readonly=True)
    used = fields.Boolean(readonly=True)

    @api.model
    def _enabled(self):
        return self.env["ir.config_parameter"].sudo().get_bool(PARAM_PREFIX + "enabled")

    @api.model
    def _password_login_off(self):
        return self._enabled() and self.env["ir.config_parameter"].sudo().get_bool(
            PARAM_PREFIX + "disable_password"
        )

    @api.model
    def _send_job(self):
        return self.env.ref(SEND_CRON, raise_if_not_found=False)

    @api.model
    def _get_param(self, name):
        default, low, high = SETTINGS[name]
        value = self.env["ir.config_parameter"].sudo().get_int(PARAM_PREFIX + name, 0)
        return value if low <= value <= high else default

    @api.model
    def _sending_codes(self):
        """Whether the send job is active, and has run since the oldest
        request that waits longer than a code is valid. A job busy with many
        requests reports progress, so a flood of requests does not count as
        stalled."""
        job = self._send_job()
        if not (job and job.sudo().active):
            return False
        overdue = fields.Datetime.now() - timedelta(
            minutes=self._get_param("validity_minutes")
        )
        oldest = (
            self.env["auth.email.otp.log"]
            .sudo()
            .search(
                [("pending", "=", True), ("create_date", "<", overdue)],
                order="id",
                limit=1,
            )
        )
        if not oldest:
            return True
        return bool(
            self.env["ir.cron.progress"]
            .sudo()
            .search_count(
                [("cron_id", "=", job.id), ("write_date", ">=", oldest.create_date)],
                limit=1,
            )
        )

    @api.model
    def _hash(self, user_id, salt, code):
        return misc.hmac(
            self.env(su=True), "auth_email_otp-code", (user_id, salt, code)
        )

    @api.model
    def _issue(self, user):
        """Create a new code for ``user``, revoking older ones."""
        self._revoke(user)
        length = get_param(self.env, "code_length")
        code = str(secrets.randbelow(10**length)).zfill(length)
        salt = secrets.token_hex(16)
        validity = get_param(self.env, "validity_minutes")
        self.sudo().create(
            {
                "user_id": user.id,
                "salt": salt,
                "code_hash": self._hash(user.id, salt, code),
                "expires_at": fields.Datetime.now() + timedelta(minutes=validity),
            }
        )
        return code

    @api.model
    def _get_valid(self, user):
        return self.sudo().search(
            [
                ("user_id", "=", user.id),
                ("used", "=", False),
                ("expires_at", ">", fields.Datetime.now()),
            ]
        )

    def _check_code(self, code):
        self.ensure_one()
        return hmac.compare_digest(
            self._hash(self.user_id.id, self.salt, code), self.code_hash
        )

    @api.model
    def _verify(self, user, code, ip=None):
        """Use up ``user``'s valid code if ``code`` matches it.

        The check, and the logging of a failure toward the limits, each run
        in a transaction of their own, so that a rollback of the caller's
        (as when a JSON-RPC call raises) does not undo them.
        """
        code = normalize_code(code)
        if not code:
            return False
        try:
            with self.env.registry.cursor() as cr:
                otp = self.with_env(self.env(cr=cr, su=True))
                matched, had_code = otp._verify_locked(user, code, ip)
        except psycopg2.errors.SerializationFailure:
            _logger.warning(
                "Email login code of user %s changed while checked from %s",
                user.id,
                ip,
            )
            matched, had_code = False, True
        if matched:
            return True
        try:
            with self.env.registry.cursor() as cr:
                self.env(cr=cr, su=True)["auth.email.otp.log"]._log(
                    "failure", ip, user if had_code else None
                )
        except Exception:
            _logger.exception(
                "Failed email login code attempt of user %s from %s not logged",
                user.id,
                ip,
            )
        return False

    @api.model
    def _verify_locked(self, user, code, ip=None):
        """:return: whether ``code`` matched, and whether the user had a code"""
        valid = self._get_valid(user)[:1]
        if not valid:
            return False, False
        otp = valid.try_lock_for_update()
        if not otp:
            _logger.info(
                "Email login code of user %s refused from %s: being checked elsewhere",
                user.id,
                ip,
            )
            return False, True
        if otp._check_code(code):
            otp.used = True
            return True, True
        otp.failures += 1
        if otp.failures >= get_param(self.env, "max_failures"):
            otp.used = True
            try:
                with self.env.cr.savepoint():
                    otp._notify_revoked(ip)
            except Exception:
                _logger.exception(
                    "Could not tell user %s that their email login code was revoked",
                    otp.user_id.id,
                )
        return False, True

    def _notify_revoked(self, ip):
        self.ensure_one()
        user = self.user_id
        _logger.warning(
            "Email login code of user %s revoked after wrong codes from %s",
            user.id,
            ip,
        )
        if not user.email:
            return
        # As the system: the check may run as the user.
        template = self.env.ref("auth_email_otp.mail_template_email_otp_revoked")
        template.with_user(SUPERUSER_ID).with_context(otp_ip=ip).send_mail(
            user.id,
            email_values={
                "email_to": user.email,
                "recipient_ids": [],
                "partner_ids": [],
                "model": False,
                "res_id": False,
            },
        )
        # Not sent now, while the code's row is locked: the mail job is woken
        # to send it.
        mail_job = self.env.ref(
            "mail.ir_cron_mail_scheduler_action", raise_if_not_found=False
        )
        if mail_job:
            mail_job.sudo()._trigger()

    @api.model
    def _revoke(self, users):
        self.sudo().search([("user_id", "in", users.ids), ("used", "=", False)]).write(
            {"used": True}
        )

    @api.autovacuum
    def _gc_auth_email_otp(self):
        limit = fields.Datetime.now() - timedelta(days=1)
        records = self.sudo().search(
            [("expires_at", "<", limit)], limit=GC_UNLINK_LIMIT
        )
        records.unlink()
        return len(records), len(records) == GC_UNLINK_LIMIT
