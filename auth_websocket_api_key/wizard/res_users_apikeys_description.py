# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import fields, models

from ..models.res_users_apikeys import WEBSOCKET_SCOPE


class ResUsersApikeysDescription(models.TransientModel):
    _inherit = "res.users.apikeys.description"

    scope = fields.Selection(
        selection_add=[(WEBSOCKET_SCOPE, "WebSocket API Key")],
        ondelete={WEBSOCKET_SCOPE: "set default"},
    )
