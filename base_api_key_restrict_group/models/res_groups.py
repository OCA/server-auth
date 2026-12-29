# Copyright 2026 Moduon Team S.L.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)
from odoo import models


class ResGroups(models.Model):
    _inherit = "res.groups"

    def _get_light_group_xmlids(self):
        # Otherwise, the group would turn light users into regular ones
        return (
            *super()._get_light_group_xmlids(),
            "base_api_key_restrict_group.group_api_key_generate",
        )
