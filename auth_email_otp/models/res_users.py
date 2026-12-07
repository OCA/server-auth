# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
import time

from odoo import api, models
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.tools import email_normalize
from odoo.tools.mail import email_anonymize

from .auth_email_otp import (
    MailSendFailed,
    enabled,
    get_param,
    limit_key,
    password_login_off,
    send_job,
    sending_codes,
)
from .auth_email_otp_log import EMAIL_CHANGE_WAIT

_logger = logging.getLogger(__name__)

CREDENTIAL_TYPE = "email_otp"
# The only page that logs in with an email code: it has the captcha, and it
# commits the failures it logs.
LOGIN_ROUTE = "/web/login/email_otp"
# Login methods that "No password login" turns off.
PASSWORD_AUTH_METHODS = ("password", "ldap")
# Fields whose change revokes the codes already sent; a change of the email
# revokes them in res.partner.
REVOKING_FIELDS = ("login", "password", "active", "partner_id")
MAX_LOGIN_LENGTH = 256
MAX_USER_AGENT_LENGTH = 256
# Sentinel: set only by res.users.write, so that res.partner.write does not
# tell the old address a second time. No RPC client can send an object.
USER_EMAIL_WRITE = object()
SEND_JOB_WARNING_INTERVAL = 3600
_send_job_warned = {}


def warn_send_job_down(env):
    """Log, at most once an hour per database and worker process, that codes
    are not sent."""
    dbname = env.cr.dbname
    now = time.monotonic()
    if now - _send_job_warned.get(dbname, -SEND_JOB_WARNING_INTERVAL) < (
        SEND_JOB_WARNING_INTERVAL
    ):
        return
    _send_job_warned[dbname] = now
    _logger.warning(
        "Email login codes are not being sent (the scheduled action that sends "
        "them is missing, inactive or has not run in time): password login, "
        "if turned off, is back until they are sent again"
    )


class RateLimited(AccessDenied):
    """A limit refused the attempt; the message says so to the user."""


def remote_addr():
    """The client's address as the limits count it."""
    if not request:
        return "n/a"
    return limit_key(request.httprequest.environ.get("REMOTE_ADDR", "n/a"))


def user_agent():
    if not request:
        return False
    return request.httprequest.user_agent.string[:MAX_USER_AGENT_LENGTH]


def mask_email(email):
    """``email`` with most of its local part hidden."""
    return email_anonymize(email_normalize(email or "")) or "***"


class ResUsers(models.Model):
    _inherit = "res.users"

    @api.model
    def _auth_email_otp_find_user(self, login):
        """The active user whose login is ``login``, or else the only one
        whose email it is."""
        login = (login or "").strip()
        if not login:
            return self.browse()
        users = self.sudo()
        user = users.search(
            self._get_login_domain(login), order=self._get_login_order(), limit=1
        )
        if not user:
            user = users.search(self._get_email_domain(login), limit=2)
            if len(user) != 1:
                user = self.browse()
        return user

    @api.model
    def _auth_email_otp_request(self, login):
        """Queue a code for ``login``, for the send job.

        Whether ``login`` matches a user is only looked at by that job, so
        the login page answers the same for every login. Only the caller's
        IP limits raise.
        """
        ip = remote_addr()
        Log = self.env["auth.email.otp.log"]
        Log._lock(f"ip:{ip}")
        if Log._ip_blocked(ip, "send") or Log._ip_blocked(ip, "failure"):
            _logger.warning("Email login code refused for IP %s: rate limited", ip)
            raise RateLimited(self.env._("Too many attempts. Please try again later."))
        Log._log(
            "send",
            ip,
            login=login[:MAX_LOGIN_LENGTH],
            pending=True,
            user_agent=user_agent(),
            website_id=self.env.website.id,
        )
        job = send_job(self.env)
        if job:
            job.sudo()._trigger()

    def _auth_email_otp_send_code(self, ip, entry=None):
        """Email this user a new code.

        For a queued ``entry``, a refusal is logged and a mail failure raises
        ``MailSendFailed``, for a retry. Otherwise both raise ``UserError``,
        whose rollback drops the code and its count.

        :return: the masked address the code went to, or ``False`` when a
            queued ``entry`` was refused
        """
        self.ensure_one()
        Log = self.env["auth.email.otp.log"].sudo()
        Log._lock(f"user:{self.id}")
        refusal = self._auth_email_otp_send_refusal(ip)
        if refusal:
            _logger.info(
                "No email login code for user %s from %s: %s", self.id, ip, refusal
            )
            if entry:
                return False
            raise UserError(refusal)
        if entry:
            entry.user_id = self
        else:
            Log._log("send", ip, self, user_agent=user_agent())
        code = self.env["auth.email.otp"]._issue(self)
        # Saved now: a conflict with a concurrent check then fails before the
        # mail leaves, not after it, which would mail a code rolled back.
        self.env["auth.email.otp"].flush_model()
        template = self.env.ref("auth_email_otp.mail_template_email_otp").sudo()
        mail_id = template.with_context(
            otp_code=code,
            otp_validity=get_param(self.env, "validity_minutes"),
            otp_ip=ip,
        ).send_mail(
            self.id,
            force_send=True,
            email_values={
                "email_to": self.email,
                "recipient_ids": [],
                "partner_ids": [],
                "auto_delete": True,
                # Not linked to the user, whose messages others can read.
                "model": False,
                "res_id": False,
            },
        )
        mail = self.env["mail.mail"].sudo().browse(mail_id).exists()
        if mail.state in ("exception", "cancel"):
            reason = mail.failure_reason or mail.state
            _logger.error("Email login code for user %s not sent: %s", self.id, reason)
            if entry:
                raise MailSendFailed(reason, self)
            raise UserError(
                self.env._("The email could not be sent. Please try again later.")
            )
        _logger.info("Email login code for user %s requested from %s", self.id, ip)
        return mask_email(self.email)

    def _auth_email_otp_send_identity_code(self, ip):
        """Email this user a code to confirm their identity."""
        self.ensure_one()
        if CREDENTIAL_TYPE not in self._get_auth_methods():
            raise UserError(
                self._auth_email_otp_send_refusal(ip)
                or self.env._("Login codes cannot confirm your identity here.")
            )
        return self._auth_email_otp_send_code(ip)

    def _auth_email_otp_send_refusal(self, ip):
        """Why no code can be sent to this user now, or ``None``."""
        self.ensure_one()
        Log = self.env["auth.email.otp.log"]
        if not self.email:
            return self.env._("Your account has no email address.")
        if self._auth_email_otp_mailbox_only():
            return self.env._(
                "Login codes are not available for accounts with two-factor "
                "authentication by email."
            )
        if Log._email_change_waiting(self):
            return self.env._(
                "Your email address was changed recently: codes can be sent "
                "to it %(hours)s hours after the change.",
                hours=int(EMAIL_CHANGE_WAIT.total_seconds() // 3600),
            )
        if Log._user_send_blocked(self, ip):
            return self.env._("Too many codes were requested. Please try again later.")
        return None

    @api.model
    def _auth_email_otp_enabled(self):
        return enabled(self.env)

    @api.model
    def _auth_email_otp_password_login_off(self):
        """Whether "No password login" is in effect: turned on, and codes are
        being sent."""
        return password_login_off(self.env) and sending_codes(self.env)

    def _auth_email_otp_no_password(self, email=None):
        """Whether "No password login" applies to this user, with their
        address or ``email``."""
        self.ensure_one()
        return bool(
            password_login_off(self.env)
            and (self.email if email is None else email)
            and self._is_internal()
            and not self._has_group("auth_email_otp.group_password_login")
        )

    def _auth_email_otp_no_password_now(self):
        """Whether this user cannot log in with a password now: they can
        while codes are not being sent, and for an hour after their code
        mail failed."""
        self.ensure_one()
        if not self._auth_email_otp_no_password():
            return False
        if not sending_codes(self.env):
            warn_send_job_down(self.env)
            return False
        return not self.env["auth.email.otp.log"]._mail_failed_recently(self)

    def _auth_email_otp_mailbox_only(self):
        """Whether a code would leave the mailbox as the only factor, with
        auth_totp_mail mailing the second factor to it too."""
        self.ensure_one()
        return (
            self._mfa_type() == "totp_mail"
            and not self._auth_email_otp_no_password_now()
        )

    def _login(self, credential, user_agent_env):
        if credential.get("type") != CREDENTIAL_TYPE:
            auth_info = super(
                ResUsers, self.with_context(auth_email_otp_login=True)
            )._login(credential, user_agent_env=user_agent_env)
            # Also here, for modules checking credentials after this one, such
            # as auth_ldap.
            if (
                auth_info.get("auth_method") in PASSWORD_AUTH_METHODS
                and (user_agent_env or {}).get("interactive", True)
                and self.sudo()
                .browse(auth_info["uid"])
                ._auth_email_otp_no_password_now()
            ):
                _logger.info(
                    "Password login refused for user %s: turned off", auth_info["uid"]
                )
                raise AccessDenied()
            return auth_info
        ip = remote_addr()
        if not (request and request.httprequest.path == LOGIN_ROUTE):
            # Only the code page has the captcha and commits the failures.
            _logger.warning(
                "Email login code refused for IP %s: not sent from the login page",
                ip,
            )
            raise AccessDenied()
        Log = self.env["auth.email.otp.log"]
        Log._lock(f"ip:{ip}")
        if Log._ip_blocked(ip, "failure"):
            # Not logged, so that the lockout does not extend itself.
            _logger.warning("Email login code refused for IP %s: locked out", ip)
            raise RateLimited(self.env._("Too many attempts. Please try again later."))
        user = self._auth_email_otp_find_user(credential.get("login"))
        if user:
            credential["login"] = user.login
        # auth_ldap reads it when no user has this login.
        credential.setdefault("password", "")
        try:
            return super()._login(credential, user_agent_env=user_agent_env)
        except AccessDenied:
            if not user:
                # Codes checked for a user log their own failures.
                Log._log("failure", ip)
            raise

    def _check_credentials(self, credential, env):
        if credential.get("type") == CREDENTIAL_TYPE:
            return self._auth_email_otp_check(credential)
        auth_info = super()._check_credentials(credential, env)
        # Refused here too, so that core does not record the login first.
        if (
            auth_info.get("auth_method") in PASSWORD_AUTH_METHODS
            and self.env.context.get("auth_email_otp_login")
            and (env or {}).get("interactive", True)
            and self.env.user._auth_email_otp_no_password_now()
        ):
            _logger.info(
                "Password login refused for user %s: turned off", self.env.user.id
            )
            raise AccessDenied()
        return auth_info

    def _auth_email_otp_one_factor(self):
        """Whether this user's only methods are a password and a code, which
        are both a first factor: one of them confirms their identity."""
        self.ensure_one()
        methods = set(self._get_auth_methods())
        return CREDENTIAL_TYPE in methods and methods <= {"password", CREDENTIAL_TYPE}

    def _auth_email_otp_check(self, credential):
        user = self.env.user
        if not enabled(self.env):
            _logger.info(
                "Email login code refused for user %s: email codes are off", user.id
            )
            raise AccessDenied()
        ip = remote_addr()
        Log = self.env["auth.email.otp.log"]
        Log._lock(f"user:{user.id}")
        if Log._user_failures_blocked(user, ip):
            # Answered as a wrong code, so that the page does not tell which
            # accounts exist, and not logged, so that it does not extend itself.
            _logger.warning("Email login code refused for user %s: locked out", user.id)
            raise AccessDenied()
        if user._auth_email_otp_mailbox_only():
            _logger.info(
                "Email login code refused for user %s: second factor by email",
                user.id,
            )
            raise AccessDenied()
        if not self.env["auth.email.otp"]._verify(
            user, credential.get("email_otp_code"), ip=ip
        ):
            raise AccessDenied()
        Log._clear_sends(user)
        # auth_totp_mail would mail its code to the same mailbox: skipped.
        mfa = "skip" if user._mfa_type() == "totp_mail" else "default"
        return {"uid": user.id, "auth_method": CREDENTIAL_TYPE, "mfa": mfa}

    def _get_auth_methods(self):
        methods = super()._get_auth_methods()
        no_password = self._auth_email_otp_no_password_now()
        if no_password and "password" in methods:
            methods.remove("password")
        # One factor: not in place of a password and a second factor. Kept
        # during the wait after an email change when it is the only method,
        # so that the user is told why no code comes.
        if (
            enabled(self.env)
            and self.email
            and (
                no_password
                or (
                    not self._mfa_type()
                    and not self.env["auth.email.otp.log"]._email_change_waiting(self)
                )
            )
        ):
            methods.append(CREDENTIAL_TYPE)
        return methods

    def _rpc_api_keys_only(self):
        self.ensure_one()
        # Whether or not codes are being sent: API keys need no mail.
        return self._auth_email_otp_no_password() or super()._rpc_api_keys_only()

    def write(self, vals):
        users = self
        if "email" in vals:
            users = self.with_context(auth_email_otp_user_email_write=USER_EMAIL_WRITE)
        res = super(ResUsers, users).write(vals)
        if any(name in vals for name in REVOKING_FIELDS):
            self.env["auth.email.otp"]._revoke(self)
        return res
