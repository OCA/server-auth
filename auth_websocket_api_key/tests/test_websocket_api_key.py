# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from odoo import fields
from odoo.exceptions import AccessDenied
from odoo.http.session import Session, SessionExpiredException
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger

from odoo.addons.bus.tools.notifications import json_dump

from ..models.res_users_apikeys import WEBSOCKET_SCOPE


class TestWebsocketApiKey(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="websocket_api_key_test")
        cls.keys = cls.env["res.users.apikeys"].with_user(cls.user).sudo()
        cls.expiry = fields.Datetime.now() + timedelta(hours=1)
        cls.key = cls.keys._generate(WEBSOCKET_SCOPE, "WebSocket test", cls.expiry)
        cls.rpc_key = cls.keys._generate("rpc", "RPC test", cls.expiry)
        cls.env.flush_all()

    def _headers(self, key):
        return {"Authorization": f"Bearer {key}"}

    def test_native_scope(self):
        self.assertIn(
            WEBSOCKET_SCOPE,
            self.env["res.users.apikeys.description"]
            ._fields["scope"]
            .get_values(self.env),
        )
        self.assertEqual(
            self.keys._websocket_header_user(self._headers(self.key)), self.user.id
        )
        self.assertFalse(self.keys._check_credentials(scope="rpc", key=self.key))
        self.assertFalse(self.keys._websocket_header_user({}))
        for token in ("", "invalid", self.rpc_key):
            with self.subTest(token_type=type(token)), self.assertRaises(AccessDenied):
                self.keys._websocket_header_user(self._headers(token))

    def test_websocket_key_revocation(self):
        self.keys.search(
            [("user_id", "=", self.user.id), ("name", "=", "WebSocket test")]
        ).unlink()
        with self.assertRaises(AccessDenied):
            self.keys._websocket_header_user(self._headers(self.key))

    def test_user_deactivation(self):
        self.user.active = False
        self.env.flush_all()
        with self.assertRaises(AccessDenied):
            self.keys._websocket_header_user(self._headers(self.key))

    def test_expired_key(self):
        self.keys.search(
            [("user_id", "=", self.user.id), ("name", "=", "WebSocket test")]
        ).expiration_date = fields.Datetime.now() - timedelta(hours=1)
        self.env.flush_all()
        with self.assertRaises(AccessDenied):
            self.keys._websocket_header_user(self._headers(self.key))

    def test_channel_list_without_bound_request(self):
        # Other addons may call this hook outside a live WebSocket request.
        core_request = Mock()
        core_request.session.uid = self.user.id
        with patch("odoo.addons.bus.models.ir_websocket.request", core_request):
            channels = (
                self.env["ir.websocket"]
                .with_user(self.user)
                ._build_bus_channel_list([])
            )
        for record in (self.user, self.user.partner_id):
            matching = [
                channel
                for channel in channels
                if getattr(channel, "_name", None) == record._name
            ]
            self.assertIn(record, matching)

    def test_native_header_authentication(self):
        ws = SimpleNamespace(
            session=Session({"uid": None, "db": self.env.cr.dbname}, "test-session"),
            httprequest=SimpleNamespace(headers=self._headers(self.key)),
            env=self.env,
            update_env=Mock(),
        )
        with patch(
            "odoo.addons.auth_websocket_api_key.models.ir_websocket.wsrequest", ws
        ):
            self.env["ir.websocket"]._authenticate()
            ws.update_env.assert_called_once_with(user=self.user.id, su=False)
            self.assertEqual(ws._websocket_header_uid, self.user.id)
            self.assertFalse(ws.session.uid)
            self.assertNotIn(self.key, str(dict(ws.session)))
            ws.httprequest.headers = self._headers(self.rpc_key)
            with self.assertRaises(SessionExpiredException):
                self.env["ir.websocket"]._authenticate()

    def test_old_session_marker_is_not_authentication(self):
        ws = SimpleNamespace(
            session=Session(
                {"uid": None, "auth_websocket_api_key_id": 1}, "test-session"
            ),
            httprequest=SimpleNamespace(headers={}),
            env=self.env,
            update_env=Mock(),
        )
        with (
            patch(
                "odoo.addons.auth_websocket_api_key.models.ir_websocket.wsrequest",
                ws,
            ),
            patch("odoo.addons.bus.models.ir_websocket.wsrequest", ws),
        ):
            self.env["ir.websocket"]._authenticate()
        ws.update_env.assert_called_once_with(user=self.env.ref("base.public_user").id)


@tagged("post_install", "-at_install")
class TestWebsocketApiKeyHttp(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="websocket_api_key_http")
        cls.other_user = new_test_user(cls.env, login="websocket_api_key_other")
        keys = cls.env["res.users.apikeys"].with_user(cls.user).sudo()
        expiry = fields.Datetime.now() + timedelta(hours=1)
        cls.key = keys._generate(WEBSOCKET_SCOPE, "WebSocket test", expiry)
        cls.rpc_key = keys._generate("rpc", "RPC test", expiry)
        cls.env.flush_all()

    def _jsonrpc(self, path, params=None, headers=None):
        response = self.url_open(
            path,
            headers=headers,
            json={"jsonrpc": "2.0", "method": "call", "id": 1, "params": params or {}},
        )
        response.raise_for_status()
        return response, response.json()

    def _poll(self, key=None, last=None, first=True):
        return self._jsonrpc(
            "/websocket/peek_notifications",
            {"channels": [], "last": last, "is_first_poll": first},
            headers={"Authorization": f"Bearer {key}"} if key is not None else None,
        )

    def test_header_poll_resume_and_scope_isolation(self):
        self.authenticate(None, None)
        response, data = self._poll(self.key)
        last = data["result"]["last_id"]
        self.assertIsInstance(last, int)
        self.session = response.session
        self.assertFalse(self.session.uid)
        self.assertNotIn(self.key, str(dict(self.session)))
        own, other = (
            self.env["bus.bus"]
            .sudo()
            .create(
                [
                    {
                        "channel": json_dump(
                            (self.env.cr.dbname, "res.users", user.id)
                        ),
                        "message": json_dump(
                            {"type": "websocket_api_key_test", "payload": user.id}
                        ),
                    }
                    for user in (self.user, self.other_user)
                ]
            )
        )
        _response, data = self._poll(self.key, last, first=False)
        ids = {notification["id"] for notification in data["result"]["notifications"]}
        self.assertIn(own.id, ids)
        self.assertNotIn(other.id, ids)
        # Fresh anonymous session + saved cursor: no replay of consumed notification.
        self.authenticate(None, None)
        _response, data = self._poll(self.key, own.id)
        self.assertNotIn(
            own.id, {item["id"] for item in data["result"]["notifications"]}
        )
        _response, data = self._poll(last=last)
        self.assertNotIn(
            own.id, {item["id"] for item in data["result"]["notifications"]}
        )

    def test_header_not_a_web_session(self):
        self.authenticate(None, None)
        response, data = self._poll(self.key)
        self.assertIn("last_id", data["result"])
        self.session = response.session
        self.assertFalse(self.session.uid)
        for headers in (None, {"Authorization": f"Bearer {self.key}"}):
            _response, data = self._jsonrpc(
                "/web/session/get_session_info", headers=headers
            )
            self.assertIn("error", data)

    @mute_logger("odoo.http")
    def test_key_not_a_password(self):
        self.authenticate(None, None)
        _response, data = self._jsonrpc(
            "/web/session/authenticate",
            {"db": self.env.cr.dbname, "login": self.user.login, "password": self.key},
        )
        self.assertIn("error", data)

    def test_rpc_key_not_accepted(self):
        self.authenticate(None, None)
        _response, data = self._poll(self.rpc_key)
        self.assertIn("error", data)

    def test_normal_password_session_unchanged(self):
        self.authenticate(self.user.login, self.user.login)
        _response, data = self._jsonrpc("/web/session/get_session_info")
        self.assertEqual(data["result"]["uid"], self.user.id)
