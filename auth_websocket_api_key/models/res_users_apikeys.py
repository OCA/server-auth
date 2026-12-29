# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import api, fields, models
from odoo.exceptions import AccessDenied
from odoo.tools import SQL, api_key

from odoo.addons.base.models.res_users import INDEX_SIZE

WEBSOCKET_SCOPE = "websocket"
SESSION_KEY = "auth_websocket_api_key_id"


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

    @api.model
    def _websocket_key_id(self, key):
        """Verify an explicitly scoped native key and identify its exact record."""
        if not isinstance(key, str) or not api_key.is_api_key(key):
            raise AccessDenied()
        uid = self._check_credentials(scope=WEBSOCKET_SCOPE, key=key)
        if not uid:
            raise AccessDenied()
        # Native credential verification returns a uid, not the key row id.
        # The index is the same prefix used by Odoo's native key verifier.
        # Fail closed if more than one matching live record shares that prefix.
        self.env.cr.execute(
            SQL(
                """
                SELECT id
                  FROM %s
                 WHERE user_id = %s
                   AND scope = %s
                   AND index = %s
                   AND (expiration_date IS NULL
                        OR expiration_date >= now() AT TIME ZONE 'utc')
                """,
                SQL.identifier(self._table),
                uid,
                WEBSOCKET_SCOPE,
                key[:INDEX_SIZE],
            )
        )
        ids = self.env.cr.fetchall()
        if len(ids) != 1:
            raise AccessDenied()
        key_id = ids[0][0]
        if not self._websocket_key_user(key_id):
            raise AccessDenied()
        return key_id

    @api.model
    def _websocket_key_user(self, key_id):
        """Resolve a still valid key; recheck expiration and revocation."""
        if not isinstance(key_id, int) or isinstance(key_id, bool):
            return False
        # The anonymous session has no access to API key records. Only this
        # constrained metadata lookup needs sudo; the websocket env does not.
        key = self.sudo().search(
            [
                ("id", "=", key_id),
                ("scope", "=", WEBSOCKET_SCOPE),
                ("user_id.active", "=", True),
                "|",
                ("expiration_date", "=", False),
                ("expiration_date", ">=", fields.Datetime.now()),
            ],
            limit=1,
        )
        if key and key.user_id._is_internal():
            return key.user_id.id
        return False

    @api.model
    def _websocket_session_user(self, session):
        """Resolve an anonymous, database-bound websocket session."""
        if session.uid or session.db != self.env.cr.dbname:
            return False
        return self._websocket_key_user(session.get(SESSION_KEY))
