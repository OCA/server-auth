# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import email_normalize

from .res_users import USER_EMAIL_WRITE, remote_addr


def _same_email(email):
    # Invalid addresses do not normalize: compared trimmed and lowercased.
    return email_normalize(email or "") or (email or "").strip().lower()


class ResPartner(models.Model):
    _inherit = "res.partner"

    def write(self, vals):
        if "email" not in vals:
            return super().write(vals)
        partners = self.sudo().with_context(active_test=False)
        old_emails = {partner.id: partner.email for partner in partners}
        changer = self.env.user
        # With the address from before the write, which may remove it.
        own_locked = (
            changer.partner_id in partners
            and not changer._is_superuser()
            and changer._auth_email_otp_no_password(
                old_emails[changer.partner_id.id] or False
            )
        )
        res = super().write(vals)
        changed = partners.filtered(
            lambda p: _same_email(p.email) != _same_email(old_emails[p.id])
        )
        if own_locked and changer.partner_id in changed:
            # Codes are their only way in: a session taken over must not
            # redirect them, nor get password login back by removing it.
            raise UserError(
                self.env._(
                    "Ask an administrator to change your email address: you "
                    "log in with codes sent to it."
                )
            )
        users = changed.user_ids
        if not users:
            return res
        self.env["auth.email.otp"]._revoke(users)
        wait = changer in users or not changer._is_admin()
        Log = self.env["auth.email.otp.log"]
        for user in users:
            if wait:
                Log._log("email_change", remote_addr(), user)
            old_email = old_emails[user.partner_id.id]
            if (
                old_email
                and self.env.context.get("auth_email_otp_user_email_write")
                is not USER_EMAIL_WRITE
            ):
                # A change made on the user is told to the old address by
                # the mail module: not a second time.
                user._notify_security_setting_update(
                    self.env._("Security Update: Email Changed"),
                    self.env._(
                        "Your account email has been changed from "
                        "%(old_email)s to %(new_email)s.",
                        old_email=old_email,
                        new_email=user.email,
                    ),
                    mail_values={"email_to": old_email},
                    suggest_password_reset=False,
                )
        return res
