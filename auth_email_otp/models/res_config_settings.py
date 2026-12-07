# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command, api, fields, models
from odoo.exceptions import ValidationError

from .auth_email_otp import PARAM_PREFIX, SETTINGS, sending_codes


def _setting(string, name):
    return fields.Integer(
        string, config_parameter=PARAM_PREFIX + name, default=SETTINGS[name][0]
    )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    auth_email_otp_enabled = fields.Boolean(
        "Email OTP login",
        config_parameter=PARAM_PREFIX + "enabled",
    )
    auth_email_otp_validity_minutes = _setting(
        "Code validity (minutes)", "validity_minutes"
    )
    auth_email_otp_code_length = _setting("Code length", "code_length")
    auth_email_otp_max_failures = _setting("Wrong tries per code", "max_failures")
    auth_email_otp_max_sends = _setting("Codes per user and IP", "max_sends")
    auth_email_otp_max_sends_user = _setting(
        "Codes per user from all IPs", "max_sends_user"
    )
    auth_email_otp_max_sends_ip = _setting("Code requests per IP", "max_sends_ip")
    auth_email_otp_max_failures_ip = _setting("Wrong codes per IP", "max_failures_ip")
    auth_email_otp_max_failures_user = _setting(
        "Wrong codes per user", "max_failures_user"
    )
    auth_email_otp_lockout_minutes = _setting(
        "Limit window (minutes)", "lockout_minutes"
    )
    auth_email_otp_disable_password = fields.Boolean(
        "No password login for internal users",
        config_parameter=PARAM_PREFIX + "disable_password",
    )
    auth_email_otp_sending = fields.Boolean(
        "Login codes are being sent", compute="_compute_auth_email_otp_sending"
    )

    def _compute_auth_email_otp_sending(self):
        self.auth_email_otp_sending = sending_codes(self.env)

    @api.constrains(*(f"auth_email_otp_{name}" for name in SETTINGS))
    def _check_auth_email_otp_ranges(self):
        for settings in self:
            for name, (_default, low, high) in SETTINGS.items():
                field_name = f"auth_email_otp_{name}"
                if not low <= settings[field_name] <= high:
                    raise ValidationError(
                        self.env._(
                            "%(setting)s must be between %(low)s and %(high)s.",
                            setting=self._fields[field_name].get_description(self.env)[
                                "string"
                            ],
                            low=low,
                            high=high,
                        )
                    )

    def set_values(self):
        if not self.auth_email_otp_enabled:
            self.auth_email_otp_disable_password = False
        icp = self.env["ir.config_parameter"].sudo()
        already_on = icp.get_bool(PARAM_PREFIX + "disable_password")
        res = super().set_values()
        if self.auth_email_otp_disable_password and not already_on:
            # Whoever turns password login off keeps it, in case mail fails.
            group = self.env.ref("auth_email_otp.group_password_login")
            group.sudo().user_ids = [Command.link(self.env.user.id)]
        return res
