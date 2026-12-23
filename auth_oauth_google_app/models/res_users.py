# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def _deactivate_portal_user(self, **post):
        """A deleted account lets go of its OAuth link, so the same Google account can
        make a new one. The user is only archived until Odoo's cron deletes it, and an
        archived user is not found when signing in, while its link would still block a
        new account (unique provider and OAuth user id)."""
        result = super()._deactivate_portal_user(**post)
        self.sudo().write(
            {
                "oauth_provider_id": False,
                "oauth_uid": False,
                "oauth_access_token": False,
            }
        )
        return result
