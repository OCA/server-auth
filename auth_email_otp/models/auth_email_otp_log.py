# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from contextlib import contextmanager
from datetime import timedelta

from odoo import api, fields, models
from odoo.sql_db import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY
from odoo.tools import SQL
from odoo.tools.constants import GC_UNLINK_LIMIT

from .auth_email_otp import (
    CodeNotSent,
    MailSendFailed,
    enabled,
    get_param,
    limit_key,
    send_job,
)

_logger = logging.getLogger(__name__)

# First key of the PostgreSQL advisory locks taken by this module.
ADVISORY_LOCK_KEY = 0x0E0C
# How long email codes stay off after an email change by the user or a
# non-administrator.
EMAIL_CHANGE_WAIT = timedelta(hours=24)
# How long an address a user logged in from stays known: the limits on that
# user from all IPs do not block it.
KNOWN_IP_PERIOD = timedelta(days=30)
# How long a user has password login back after their code mail failed.
MAIL_FAILED_PERIOD = timedelta(hours=1)


class AuthEmailOtpLog(models.Model):
    """Code requests, wrong codes and email changes, counted for the limits.

    A code request is stored as pending, with the typed login, and sent by a
    background job: the login page does the same work for every login.
    """

    _name = "auth.email.otp.log"
    _description = "Email login code attempt"
    _order = "id desc"

    ip = fields.Char("IP address", readonly=True)
    user_id = fields.Many2one("res.users", ondelete="cascade", readonly=True)
    kind = fields.Selection(
        [
            ("send", "Code requested"),
            ("failure", "Wrong code"),
            ("email_change", "Email changed"),
        ],
        required=True,
        readonly=True,
    )
    login = fields.Char(
        readonly=True, help="Typed login, kept until the request is handled"
    )
    pending = fields.Boolean(readonly=True)
    dropped = fields.Boolean(
        readonly=True,
        help="Not sent, for a failure, until the code would have expired: the "
        "user has password login back for an hour",
    )
    user_agent = fields.Char(readonly=True)
    website_id = fields.Many2one(
        "website",
        ondelete="cascade",
        readonly=True,
        help="Website the login was typed on",
    )

    _ip_kind_date_idx = models.Index("(ip, kind, create_date)")
    _pending_idx = models.Index("(id) WHERE pending")
    _dropped_idx = models.Index("(write_date) WHERE dropped")
    _user_kind_date_idx = models.Index("(user_id, kind, create_date)")

    @api.model
    def _lock(self, key):
        """Serialize the checks on ``key`` until the end of the transaction."""
        self.env.cr.execute(
            SQL(
                "SELECT pg_advisory_xact_lock(%s, hashtext(%s))", ADVISORY_LOCK_KEY, key
            )
        )

    @contextmanager
    def _latest(self):
        """This model in a new transaction, which sees the entries committed
        since this one started: the limits count them once ``_lock`` waited
        for the request that made them."""
        with self.env.registry.cursor() as cr:
            yield self.with_env(self.env(cr=cr, su=True))

    def _domain(self, kind, ip=None, user=None, since=None):
        if since is None:
            minutes = get_param(self.env, "lockout_minutes")
            since = fields.Datetime.now() - timedelta(minutes=minutes)
        domain = [("kind", "=", kind), ("create_date", ">=", since)]
        if ip is not None:
            domain.append(("ip", "=", ip))
        if user is not None:
            domain.append(("user_id", "=", user.id))
        return domain

    @api.model
    def _ip_blocked(self, ip, kind):
        limit_name = "max_sends_ip" if kind == "send" else "max_failures_ip"
        with self._latest() as Log:
            count = Log.search_count(self._domain(kind, ip=ip))
        return count >= get_param(self.env, limit_name)

    @api.model
    def _known_ip(self, user, ip):
        """Whether ``user`` had a session from ``ip`` lately: other IPs cannot
        lock them out there."""
        since = fields.Datetime.now() - KNOWN_IP_PERIOD
        devices = (
            self.env["res.device.log"]
            .sudo()
            .search_fetch(
                [("user_id", "=", user.id), ("last_activity", ">=", since)],
                ["ip_address"],
            )
        )
        return any(limit_key(device.ip_address) == ip for device in devices)

    @api.model
    def _user_send_blocked(self, user, ip):
        """Per user and IP, and per user from all IPs unless ``ip`` is known."""
        with self._latest() as Log:
            from_ip = Log.search_count(self._domain("send", ip=ip, user=user))
            from_all = Log.search_count(self._domain("send", user=user))
        if from_ip >= get_param(self.env, "max_sends"):
            return True
        return from_all >= get_param(self.env, "max_sends_user") and not self._known_ip(
            user, ip
        )

    @api.model
    def _user_failures_blocked(self, user, ip):
        """Per user. Each other IP counts for at most one code's wrong tries,
        so that a single IP cannot lock the user out, and none count at an
        IP the user is known at."""
        limit = get_param(self.env, "max_failures_user")
        per_ip = min(get_param(self.env, "max_failures"), limit - 1)
        with self._latest() as Log:
            counts = Log._read_group(
                self._domain("failure", user=user), ["ip"], ["__count"]
            )
        own = sum(count for entry_ip, count in counts if entry_ip == ip)
        if own >= limit:
            return True
        others = sum(min(count, per_ip) for entry_ip, count in counts if entry_ip != ip)
        return own + others >= limit and not self._known_ip(user, ip)

    @api.model
    def _email_change_waiting(self, user):
        since = fields.Datetime.now() - EMAIL_CHANGE_WAIT
        return bool(
            self.sudo().search_count(
                self._domain("email_change", user=user, since=since), limit=1
            )
        )

    @api.model
    def _mail_failed_recently(self, user):
        since = fields.Datetime.now() - MAIL_FAILED_PERIOD
        return bool(
            self.sudo().search_count(
                [
                    ("kind", "=", "send"),
                    ("user_id", "=", user.id),
                    ("dropped", "=", True),
                    ("write_date", ">=", since),
                ],
                limit=1,
            )
        )

    @api.model
    def _log(self, kind, ip, user=None, **values):
        return self.sudo().create(
            {"kind": kind, "ip": ip, "user_id": user.id if user else False, **values}
        )

    @api.model
    def _clear_sends(self, user):
        self.sudo().search([("kind", "=", "send"), ("user_id", "=", user.id)]).unlink()

    @api.model
    def _cron_send_codes(self):
        """Send the codes asked for on the login page.

        Each code is committed once sent. A request that fails is retried a
        minute later, until its code would have expired. While email codes
        are off, pending requests are dropped.
        """
        if not enabled(self.env):
            self.sudo().search([("pending", "=", True)]).write(
                {"pending": False, "login": False}
            )
            return
        in_cron = bool(self.env.context.get("cron_id"))
        IrCron = self.env["ir.cron"]
        validity = get_param(self.env, "validity_minutes")
        oldest = fields.Datetime.now() - timedelta(minutes=validity)
        entries = self.sudo().search([("pending", "=", True)], order="id")
        if in_cron:
            IrCron._commit_progress(remaining=len(entries))
        job = send_job(self.env)
        if entries and job:
            # Before sending, so that a run killed half way still retries.
            job.sudo()._trigger(fields.Datetime.now() + timedelta(minutes=1))
        for entry in entries:
            try:
                with self.env.cr.savepoint():
                    locked = entry.try_lock_for_update().filtered_domain(
                        [("pending", "=", True)]
                    )
                    if locked:
                        locked._send_pending(oldest)
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                # Codes of the user changed at the same time, by a check:
                # nothing failed, and the next run sends it.
                _logger.info(
                    "Email login code request %s from %s met a concurrent update: "
                    "kept for a retry",
                    entry.id,
                    entry.ip,
                )
            except CodeNotSent as e:
                # The savepoint undid the send: the request is kept with its
                # user, whom it gives password login back if it is dropped.
                entry.user_id = e.user
                if isinstance(e, MailSendFailed):
                    _logger.warning(
                        "Email login code request %s from %s not sent (%s): "
                        "kept for a retry",
                        entry.id,
                        entry.ip,
                        e,
                    )
                else:
                    _logger.error(
                        "Email login code request %s from %s failed: kept for a retry",
                        entry.id,
                        entry.ip,
                        exc_info=e.__cause__,
                    )
            except Exception:
                _logger.exception(
                    "Email login code request %s from %s failed: kept for a retry",
                    entry.id,
                    entry.ip,
                )
            if in_cron and not IrCron._commit_progress(1):
                break

    def _send_pending(self, oldest):
        self.ensure_one()
        login, self.login, self.pending = self.login, False, False
        if self.create_date < oldest:
            # A user is set only once sending to them failed.
            self.dropped = bool(self.user_id)
            _logger.warning(
                "Email login code request %s from %s dropped unsent, %s after it "
                "was made: check that scheduled actions and mail run",
                self.id,
                self.ip,
                fields.Datetime.now() - self.create_date,
            )
            return
        Users = self.env["res.users"].sudo().with_context(website_id=self.website_id.id)
        user = Users._auth_email_otp_find_user(login)
        if not user:
            _logger.info(
                "Email login code request %s from %s ignored: "
                "no single user has this login or email",
                self.id,
                self.ip,
            )
            return
        try:
            user._auth_email_otp_send_code(self.ip, self)
        except (CodeNotSent, *PG_CONCURRENCY_EXCEPTIONS_TO_RETRY):
            raise
        except Exception as e:
            raise CodeNotSent(str(e), user) from e

    @api.autovacuum
    def _gc_auth_email_otp_log(self):
        keep = max(
            timedelta(minutes=get_param(self.env, "lockout_minutes")),
            EMAIL_CHANGE_WAIT,
        )
        records = self.sudo().search(
            [("create_date", "<", fields.Datetime.now() - keep)],
            limit=GC_UNLINK_LIMIT,
        )
        records.unlink()
        return len(records), len(records) == GC_UNLINK_LIMIT
