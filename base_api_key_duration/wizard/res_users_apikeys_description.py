# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import api, fields, models


class ResUsersApikeysDescription(models.TransientModel):
    _inherit = "res.users.apikeys.description"

    custom_expiration_date = fields.Datetime()

    def _selection_duration(self):
        durations = super()._selection_duration()
        keys = self.env["res.users.apikeys"]
        if keys._api_key_unlimited_duration_allowed() and "0" not in dict(durations):
            durations.append(("0", self.env._("Never")))
        return [*durations, ("-1", self.env._("Custom"))]

    @api.depends("duration", "custom_expiration_date")
    def _compute_expiration_date(self):
        custom = self.filtered(lambda record: record.duration == "-1")
        other = self - custom
        result = super(ResUsersApikeysDescription, other)._compute_expiration_date()
        for record in custom:
            record.expiration_date = record.custom_expiration_date
        return result
