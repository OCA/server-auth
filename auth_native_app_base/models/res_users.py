# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    app_signup_platform = fields.Selection(
        [("ios", "iOS app"), ("android", "Android app")],
        string="Signed up in",
        readonly=True,
        copy=False,
        index="btree_not_null",
        groups="base.group_user",
        help="The native app the account was created in.",
    )
