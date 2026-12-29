# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo.exceptions import AccessDenied
from odoo.http import request, route
from odoo.http.session import SessionExpiredException

from odoo.addons.bus.controllers.websocket import WebsocketController


class WebsocketAPIKeyController(WebsocketController):
    def _authenticate_websocket_header(self):
        if request.session.uid:
            return False
        keys = request.env["res.users.apikeys"]
        try:
            uid = keys._websocket_header_user(request.httprequest.headers)
        except AccessDenied as exc:
            raise SessionExpiredException() from exc
        if uid:
            request.update_env(user=uid, su=False)
            request._websocket_header_uid = uid
        return uid

    @route()
    def peek_notifications(self, channels, last, is_first_poll=False):
        # This route is also used by Odoo.sh to service WebSocket subscriptions.
        uid = self._authenticate_websocket_header()
        if uid and last is None:
            # Capture the cursor before polling, so a client can establish a
            # durable starting point without replaying historical print jobs.
            last = request.env["bus.bus"].sudo()._bus_last_id()
            result = super().peek_notifications(channels, last, is_first_poll)
            result["last_id"] = last
            return result
        return super().peek_notifications(channels, last, is_first_poll)

    @route()
    def on_websocket_closed(self):
        self._authenticate_websocket_header()
        return super().on_websocket_closed()
