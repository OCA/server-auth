# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import api, models
from odoo.exceptions import AccessDenied
from odoo.tools import api_key

WEBSOCKET_SCOPE = "websocket"


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"

    @api.model
    def _websocket_header_user(self, headers):
        """Authenticate a WebSocket bearer token without creating a user session."""
        authorization = headers.get("Authorization", "").split(None, 1)
        if not authorization or authorization[0].lower() != "bearer":
            return False
        with self.env["res.users"]._assert_can_auth():
            if len(authorization) != 2 or not api_key.is_api_key(authorization[1]):
                raise AccessDenied()
            uid = self._check_credentials(scope=WEBSOCKET_SCOPE, key=authorization[1])
            if not uid or not self.env["res.users"].sudo().browse(uid)._is_internal():
                raise AccessDenied()
        return uid
