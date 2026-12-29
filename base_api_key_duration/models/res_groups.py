# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import fields, models


class ResGroups(models.Model):
    _inherit = "res.groups"

    api_key_allow_unlimited_duration = fields.Boolean(
        string="Allow Unlimited API Key Duration",
        groups="base.group_system",
        help="Members may create API keys without an expiration date or "
        "with an expiration beyond the standard maximum duration.",
    )
