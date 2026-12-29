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

from odoo.addons.bus.tools.notifications import json_dump

from ..models.res_users_apikeys import SESSION_KEY, WEBSOCKET_SCOPE


class TestWebsocketApiKey(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="websocket_api_key_test")
        cls.keys = cls.env["res.users.apikeys"].sudo()
        cls.expiry = fields.Datetime.now() + timedelta(hours=1)
        cls.key = (
            cls.keys.with_user(cls.user)
            .sudo()
            ._generate(WEBSOCKET_SCOPE, "WebSocket test", cls.expiry)
        )
        cls.rpc_key = (
            cls.keys.with_user(cls.user).sudo()._generate("rpc", "RPC test", cls.expiry)
        )
        cls.env.flush_all()
        cls.key_id = cls.keys._websocket_key_id(cls.key)

    def _session(self, **kwargs):
        values = {"uid": None, "db": self.env.cr.dbname, SESSION_KEY: self.key_id}
        values.update(kwargs)
        return Session(values, "test-session")

    def test_native_scope(self):
        self.assertIn(
            WEBSOCKET_SCOPE,
            self.env["res.users.apikeys.description"]
            ._fields["scope"]
            .get_values(self.env),
        )
        self.assertEqual(
            self.keys._check_credentials(scope=WEBSOCKET_SCOPE, key=self.key),
            self.user.id,
        )
        self.assertFalse(self.keys._check_credentials(scope="rpc", key=self.key))
        self.assertEqual(
            self.keys._websocket_session_user(self._session()), self.user.id
        )
        self.assertFalse(
            self.keys._websocket_session_user(self._session(db="another_database"))
        )
        self.assertFalse(
            self.keys._websocket_session_user(self._session(uid=self.user.id))
        )
        for bad_key in ("", None, 5, "not a key", self.rpc_key):
            with (
                self.subTest(bad_key=type(bad_key).__name__),
                self.assertRaises(AccessDenied),
            ):
                self.keys._websocket_key_id(bad_key)

    def test_websocket_key_revocation(self):
        self.keys.browse(self.key_id).unlink()
        self.assertFalse(self.keys._websocket_session_user(self._session()))
        with self.assertRaises(AccessDenied):
            self.keys._websocket_key_id(self.key)

    def test_user_deactivation(self):
        self.user.active = False
        self.env.flush_all()
        self.assertFalse(self.keys._websocket_session_user(self._session()))
        with self.assertRaises(AccessDenied):
            self.keys._websocket_key_id(self.key)

    def test_expired_key(self):
        self.keys.browse(self.key_id).expiration_date = (
            fields.Datetime.now() - timedelta(hours=1)
        )
        self.env.flush_all()
        self.assertFalse(self.keys._websocket_session_user(self._session()))
        with self.assertRaises(AccessDenied):
            self.keys._websocket_key_id(self.key)

    def test_channel_list_without_bound_request(self):
        # Other addons may call this hook outside a live websocket request
        # (e.g. the printer module's channel tests).
        core_request = Mock()
        core_request.session.uid = self.user.id
        with patch("odoo.addons.bus.models.ir_websocket.request", core_request):
            channels = (
                self.env["ir.websocket"]
                .with_user(self.user)
                ._build_bus_channel_list([])
            )
        self.assertIn(
            self.user,
            [
                channel
                for channel in channels
                if getattr(channel, "_name", None) == "res.users"
            ],
        )
        self.assertIn(
            self.user.partner_id,
            [
                channel
                for channel in channels
                if getattr(channel, "_name", None) == "res.partner"
            ],
        )

    def test_native_websocket_authentication(self):
        ws = SimpleNamespace(
            session=self._session(),
            httprequest=SimpleNamespace(headers={}),
            env=self.env,
            update_env=Mock(),
        )
        with patch(
            "odoo.addons.auth_websocket_api_key.models.ir_websocket.wsrequest", ws
        ):
            self.env["ir.websocket"]._authenticate()
            ws.update_env.assert_called_once_with(user=self.user.id, su=False)
            ws.session[SESSION_KEY] = -1
            with self.assertRaises(SessionExpiredException):
                self.env["ir.websocket"]._authenticate()

    def test_header_authentication_without_scoped_cookie(self):
        ws = SimpleNamespace(
            session=Session({"uid": None, "db": self.env.cr.dbname}, "test-session"),
            httprequest=SimpleNamespace(
                headers={"Authorization": f"Bearer {self.key}"}
            ),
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
            self.assertNotIn(SESSION_KEY, ws.session)
            ws.httprequest.headers["Authorization"] = f"Bearer {self.rpc_key}"
            with self.assertRaises(SessionExpiredException):
                self.env["ir.websocket"]._authenticate()

    def test_header_uses_native_scope_and_rechecks_revocation(self):
        headers = {"Authorization": f"Bearer {self.key}"}
        self.assertEqual(self.keys._websocket_header_user(headers), self.user.id)
        for token in (self.rpc_key, "invalid", ""):
            with self.assertRaises(AccessDenied):
                self.keys._websocket_header_user({"Authorization": f"Bearer {token}"})
        self.keys.browse(self.key_id).unlink()
        with self.assertRaises(AccessDenied):
            self.keys._websocket_header_user(headers)


@tagged("post_install", "-at_install")
class TestWebsocketApiKeyHttp(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="websocket_api_key_http")
        cls.other_user = new_test_user(cls.env, login="websocket_api_key_other")
        keys = cls.env["res.users.apikeys"].with_user(cls.user).sudo()
        expiration = fields.Datetime.now() + timedelta(hours=1)
        cls.key = keys._generate(WEBSOCKET_SCOPE, "WebSocket test", expiration)
        cls.rpc_key = keys._generate("rpc", "RPC test", expiration)
        cls.env.flush_all()
        cls.key_id = keys._websocket_key_id(cls.key)

    def _jsonrpc(self, path, params=None, headers=None):
        response = self.url_open(
            path,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "method": "call",
                "id": 1,
                "params": params or {},
            },
        )
        response.raise_for_status()
        return response, response.json()

    def _exchange(self, key):
        return self._jsonrpc(
            "/websocket/authenticate",
            {"db": self.env.cr.dbname, "key": key},
        )

    def _poll(self, last, first=False):
        return self._jsonrpc(
            "/websocket/peek_notifications",
            {"channels": [], "last": last, "is_first_poll": first},
        )[1]

    def test_exchange_and_websocket_poll_only(self):
        original_session = self.authenticate(None, None)
        response, data = self._exchange(self.key)
        result = data["result"]
        self.assertTrue(result["authenticated"])
        last = result["bus_info"]["last_id"]
        self.session = response.session
        self.assertNotEqual(original_session.sid, self.session.sid)
        self.assertFalse(self.session.uid)
        self.assertEqual(self.session[SESSION_KEY], self.key_id)
        self.assertNotIn(self.key, str(dict(self.session)))

        # Directly insert synthetic bus notifications, never invoke a printer.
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
        result = self._poll(last, first=True)["result"]
        ids = {notification["id"] for notification in result["notifications"]}
        self.assertIn(own.id, ids)
        self.assertNotIn(other.id, ids)

        self.env["res.users.apikeys"].sudo().browse(self.key_id).unlink()
        self.assertIn("error", self._poll(own.id))

    def test_cookie_not_a_web_session(self):
        self.authenticate(None, None)
        response, data = self._exchange(self.key)
        self.assertTrue(data["result"]["authenticated"])
        self.session = response.session
        # The scoped cookie cannot access regular authenticated HTTP routes.
        _response, data = self._jsonrpc("/web/session/get_session_info")
        self.assertIn("error", data)

    def test_key_not_a_password(self):
        self.authenticate(None, None)
        _response, data = self._jsonrpc(
            "/web/session/authenticate",
            {
                "db": self.env.cr.dbname,
                "login": self.user.login,
                "password": self.key,
            },
        )
        self.assertIn("error", data)

    def test_rpc_key_not_accepted(self):
        self.authenticate(None, None)
        _response, data = self._exchange(self.rpc_key)
        self.assertIn("error", data)
        self.assertNotIn("result", data)

    def test_normal_password_session_unchanged(self):
        self.authenticate(self.user.login, self.user.login)
        _response, data = self._jsonrpc("/web/session/get_session_info")
        self.assertEqual(data["result"]["uid"], self.user.id)

    def test_header_poll_and_no_http_session(self):
        self.authenticate(None, None)
        headers = {"Authorization": f"Bearer {self.key}"}
        last = self.env["bus.bus"].sudo()._bus_last_id()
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
                            {
                                "type": "websocket_api_key_header_test",
                                "payload": user.id,
                            }
                        ),
                    }
                    for user in (self.user, self.other_user)
                ]
            )
        )
        response, data = self._jsonrpc(
            "/websocket/peek_notifications",
            {"channels": [], "last": last, "is_first_poll": True},
            headers=headers,
        )
        ids = {item["id"] for item in data["result"]["notifications"]}
        self.assertIn(own.id, ids)
        self.assertNotIn(other.id, ids)
        self.session = response.session
        self.assertFalse(self.session.uid)
        self.assertNotIn(SESSION_KEY, self.session)
        _response, data = self._jsonrpc(
            "/web/session/get_session_info", headers=headers
        )
        self.assertIn("error", data)
        _response, data = self._jsonrpc(
            "/websocket/peek_notifications",
            {"channels": [], "last": 0, "is_first_poll": True},
            headers={"Authorization": f"Bearer {self.rpc_key}"},
        )
        self.assertIn("error", data)
