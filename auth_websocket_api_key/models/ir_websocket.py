# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import models
from odoo.http import request
from odoo.http.session import SessionExpiredException

from odoo.addons.bus.websocket import wsrequest

from .res_users_apikeys import SESSION_KEY


class IrWebsocket(models.AbstractModel):
    _inherit = "ir.websocket"

    @classmethod
    def _authenticate(cls):
        session = wsrequest.session
        # Preserve standard authentication for regular user sessions.
        if session.uid or SESSION_KEY not in session:
            return super()._authenticate()
        uid = wsrequest.env["res.users.apikeys"]._websocket_session_user(session)
        if not uid:
            raise SessionExpiredException()
        wsrequest.update_env(user=uid, su=False)

    def _build_bus_channel_list(self, channels):
        channels = super()._build_bus_channel_list(channels)
        req = request or wsrequest
        if req and not req.session.uid and SESSION_KEY in req.session:
            uid = self.env["res.users.apikeys"]._websocket_session_user(req.session)
            if uid and uid == self.env.uid:
                # Core normally adds these channels only when session.uid is
                # present. Never set that field for a websocket-scoped key.
                channels.extend([self.env.user.partner_id, self.env.user])
        return channels
