# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo.exceptions import AccessDenied
from odoo.http import request, route
from odoo.http.session import SessionExpiredException

from odoo.addons.bus.controllers.websocket import WebsocketController

from ..models.res_users_apikeys import SESSION_KEY


class WebsocketAPIKeyController(WebsocketController):
    @route(
        "/websocket/authenticate",
        type="jsonrpc",
        auth="public",
        methods=["POST"],
        readonly=False,
    )
    def authenticate_websocket(self, db, key):
        """Exchange a native scoped API key for an anonymous session cookie."""
        session = request.session
        if (
            not db
            or db != request.db
            or db != session.db
            or not session.can_save
            or session.uid
            or session.get("pre_uid")
        ):
            raise AccessDenied()
        with request.env["res.users"]._assert_can_auth():
            key_id = request.env["res.users.apikeys"]._websocket_key_id(key)

        # Do not call session authentication or set uid/login/session_token.
        # The cookie grants subscription access only, even on normal RPC routes.
        session[SESSION_KEY] = key_id
        session.should_rotate = True
        return {
            "authenticated": True,
            "bus_info": request.env["ir.http"]._get_bus_session_info(),
        }

    def _authenticate_websocket_session(self):
        session = request.session
        if session.uid:
            return
        keys = request.env["res.users.apikeys"]
        try:
            uid = keys._websocket_header_user(request.httprequest.headers)
        except AccessDenied as exc:
            raise SessionExpiredException() from exc
        if uid:
            request.update_env(user=uid, su=False)
            request._websocket_header_uid = uid
        elif SESSION_KEY in session:
            uid = keys._websocket_session_user(session)
            if not uid:
                raise SessionExpiredException()
            request.update_env(user=uid, su=False)

    @route()
    def peek_notifications(self, channels, last, is_first_poll=False):
        # Odoo.sh implements websocket subscriptions via this HTTP route.
        # The cookie remains anonymous on all other application routes.
        self._authenticate_websocket_session()
        return super().peek_notifications(channels, last, is_first_poll)

    @route()
    def on_websocket_closed(self):
        # Preserve user-specific cleanup callbacks for the Odoo.sh proxy.
        self._authenticate_websocket_session()
        return super().on_websocket_closed()
