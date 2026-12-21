# Copyright 2026 Dixmit (interactive administrative approval from ai_oca_mcp).
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Extend the existing authorization controller with a local approval step."""

from urllib.parse import urlencode

from odoo import http
from odoo.http import request

from odoo.addons.auth_oauth_server.controllers.main import OAuthServerController
from odoo.addons.auth_oauth_server.exceptions import OAuthError
from odoo.addons.auth_oauth_server.models.oauth_server import CONSENT_MAX_AGE
from odoo.addons.auth_oauth_server.utils import redirect_uri_matches, sign, verify

APPROVAL_SCOPE = "auth_oauth_server_policy.approval"


class OAuthPolicyController(OAuthServerController):
    """Keep administrator approval separate from the user's OAuth consent."""

    def _env(self):
        """Pass the request source to the registration policy."""
        env = super()._env()
        context = dict(env.context, oauth_policy_source=request.httprequest.remote_addr)
        return env(context=context)

    def _retry_url(self, client, resource, values):
        """Reconstruct the local authorization URL from verified consent values."""
        params = {
            "client_id": client.identifier,
            "resource": resource.uri,
            "response_type": "code",
            "code_challenge": values["code_challenge"],
            "code_challenge_method": "S256",
            "scope": values["scope"],
        }
        if values["redirect_uri_given"]:
            params["redirect_uri"] = values["redirect_uri"]
        if values.get("state") is not None:
            params["state"] = values["state"]
        return "/oauth/authorize?" + urlencode(params)

    def _consent_page(self, client, values):
        """Show a local approval screen instead of consent for pending clients."""
        if client.approval_state != "pending":
            return super()._consent_page(client, values)
        env = self._env()
        resource = env["oauth.server.resource"].browse(values["resource"])
        values = dict(values, policy_redirect_uris=client._get_redirect_uris())
        return self._page(
            "auth_oauth_server_policy.pending_page",
            {
                "client": client,
                "resource": resource,
                "is_admin": request.env.is_system(),
                "consent": sign(
                    env["oauth.server"]._get_consent_secret(),
                    APPROVAL_SCOPE,
                    values,
                    CONSENT_MAX_AGE,
                ),
                "retry_url": self._retry_url(client, resource, values),
            },
        )

    @http.route(
        "/oauth/authorize/client-decision",
        type="http",
        auth="user",
        methods=["POST"],
        website=True,
        multilang=False,
        sitemap=False,
    )
    def client_decision(self, consent=None, decision=None, **kwargs):
        """Make an administrator's decision and resume the original consent flow."""
        if not request.env.is_system():
            return self._error_page(
                OAuthError("access_denied", "Administrator approval is required.")
            )
        env = self._env()
        user = request.env.user
        values = verify(
            env["oauth.server"]._get_consent_secret(), APPROVAL_SCOPE, consent
        )
        if (
            not values
            or values.get("uid") != user.id
            or decision not in ("approve", "reject")
        ):
            return self._error_page(
                OAuthError(
                    "invalid_request", "The approval request is invalid or expired."
                )
            )
        client = env["oauth.server.client"].browse(values["client"]).exists()
        resource = env["oauth.server.resource"].browse(values["resource"]).exists()
        if (
            not client
            or not resource
            or client.approval_state != "pending"
            or not client._is_registration_available()
            or not resource.active
            or not resource._is_user_allowed(user)
        ):
            return self._error_page(
                OAuthError(
                    "invalid_request",
                    "The application or resource is no longer available.",
                )
            )
        registered = client._get_redirect_uris()
        if registered != values.get("policy_redirect_uris") or not any(
            redirect_uri_matches(uri, values["redirect_uri"]) for uri in registered
        ):
            return self._error_page(
                OAuthError(
                    "invalid_request", "The registered redirect URI has changed."
                )
            )
        client = client.with_user(user)
        if decision == "reject":
            client.action_reject()
            return self._error_page(
                OAuthError("access_denied", "The application was rejected.")
            )
        client.action_approve()
        return request.redirect(self._retry_url(client, resource, values), code=303)
