# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"

    @api.model
    def _api_key_unlimited_duration_allowed(self):
        # Read the administrator-controlled group option, not user input.
        return self.env.is_system() or any(
            self.env.user.sudo().all_group_ids.mapped(
                "api_key_allow_unlimited_duration"
            )
        )

    def _check_expiration_date(self, date):
        if self.env.is_system() or not self._api_key_unlimited_duration_allowed():
            return super()._check_expiration_date(date)
        if date and date <= fields.Datetime.now():
            raise ValidationError(
                self.env._("You cannot set an expiration date in the past.")
            )
