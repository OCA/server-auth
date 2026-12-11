# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import AccessDenied, UserError

from ..models.res_users import CREDENTIAL_TYPE, mask_email, remote_addr


class ResUsersIdentitycheck(models.TransientModel):
    _inherit = "res.users.identitycheck"

    auth_method = fields.Selection(
        selection_add=[(CREDENTIAL_TYPE, "Login code")],
        ondelete={CREDENTIAL_TYPE: "set default"},
    )
    email_otp_code = fields.Char("Code", store=False)
    email_otp_recipient = fields.Char(compute="_compute_email_otp")
    email_otp_available = fields.Boolean(compute="_compute_email_otp")
    email_otp_sent = fields.Boolean(readonly=True)

    @api.depends("create_uid")
    def _compute_email_otp(self):
        for wizard in self:
            user = wizard.create_uid
            wizard.email_otp_recipient = mask_email(user.email)
            wizard.email_otp_available = (
                CREDENTIAL_TYPE in user.sudo()._get_auth_methods()
            )

    @api.model
    def _get_default_auth_method(self):
        if self.env.user._auth_email_otp_no_password_now():
            return CREDENTIAL_TYPE
        return super()._get_default_auth_method()

    def _check_identity(self):
        user = self.create_uid
        if self.auth_method == CREDENTIAL_TYPE:
            if not self.email_otp_available:
                raise UserError(
                    self.env._("Login codes cannot confirm your identity here.")
                )
            credential = {
                "type": CREDENTIAL_TYPE,
                "login": user.login,
                "email_otp_code": self.env.context.get("password"),
            }
            try:
                user._check_credentials(credential, {"interactive": True})
            except AccessDenied:
                raise UserError(
                    self.env._("This code is wrong or has expired.")
                ) from None
            return
        # Only passwords: other methods, such as passkeys, are their modules'.
        if self.auth_method == "password" and user._auth_email_otp_no_password_now():
            raise UserError(
                self.env._("Password login is turned off: use a login code.")
            )
        return super()._check_identity()

    def action_auth_email_otp_send(self):
        self.ensure_one()
        self.create_uid._auth_email_otp_send_identity_code(remote_addr())
        self.write({"auth_method": CREDENTIAL_TYPE, "email_otp_sent": True})
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "name": self.env._("Security Control"),
            "target": "new",
            "views": [(False, "form")],
            "context": {"dialog_size": "medium"},
        }
