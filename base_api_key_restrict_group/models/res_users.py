# Copyright 2026 Moduon Team S.L.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)
from odoo import models

from odoo.addons.base.models.res_users import check_identity


class ResUsers(models.Model):
    _inherit = "res.users"

    # The identity check wizard only runs methods that carry the decorator
    @check_identity
    def api_key_wizard(self):
        self.env["res.users.apikeys"]._check_can_generate(None)
        return super().api_key_wizard()
