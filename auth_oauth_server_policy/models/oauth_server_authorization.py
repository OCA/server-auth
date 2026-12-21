# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Keep grant creation serialized with client rejection."""

from odoo import api, models

from odoo.addons.auth_oauth_server.exceptions import OAuthError


class OAuthServerAuthorization(models.Model):
    """Enforce the approval policy at the native authorization boundary."""

    _inherit = "oauth.server.authorization"

    @api.model
    def _create_from_consent(
        self, user, client, resource, scopes, redirect_uri, code_challenge
    ):
        """Serialize with client rejection before issuing an authorization code."""
        client.flush_recordset(["approval_state"])
        # Updating the client row forces a concurrent rejection or consent in
        # a stale repeatable-read transaction to retry before writing a grant.
        self.env.cr.execute(
            "UPDATE oauth_server_client SET approval_state = approval_state "
            "WHERE id = %s",
            (client.id,),
        )
        if not client._is_enabled():
            raise OAuthError("invalid_request", "The application is no longer allowed.")
        return super()._create_from_consent(
            user, client, resource, scopes, redirect_uri, code_challenge
        )
