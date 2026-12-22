# Copyright 2026 Vortex Dimensión Digital
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import logging
import re
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import unquote_plus, urlencode

from werkzeug.exceptions import BadRequest

from odoo.http import Controller, SessionExpiredException, request, route
from odoo.tools import hash_sign, verify_hash_signed

from ..models.oidc_server_client import TOKEN_LIFETIME

_logger = logging.getLogger(__name__)

ACCESS_TOKEN_SCOPE = "auth_oidc_server.access_token"


class OidcServerController(Controller):
    @route(
        "/.well-known/openid-configuration",
        type="http",
        auth="public",
        methods=["GET"],
        readonly=True,
        save_session=False,
    )
    def configuration(self):
        issuer = self.env["oidc.server.client"]._get_issuer()
        return request.make_json_response(
            {
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/oidc/authorize",
                "token_endpoint": f"{issuer}/oidc/token",
                "userinfo_endpoint": f"{issuer}/oidc/userinfo",
                "jwks_uri": f"{issuer}/oidc/jwks",
                "scopes_supported": ["openid", "email", "profile"],
                "response_types_supported": ["code"],
                "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "token_endpoint_auth_methods_supported": [
                    "client_secret_basic",
                    "client_secret_post",
                ],
                "code_challenge_methods_supported": ["S256"],
                "request_uri_parameter_supported": False,
            }
        )

    # Not readonly: the first call creates the key
    @route(
        "/oidc/jwks", type="http", auth="public", methods=["GET"], save_session=False
    )
    def jwks(self):
        clients = self.env["oidc.server.client"]
        jwk = clients._get_public_jwk(clients._get_private_key())
        return request.make_json_response({"keys": [jwk]})

    @route("/oidc/authorize", type="http", auth="public", methods=["GET"])
    def authorize(self, **params):
        client = self._get_client(params.get("client_id"))
        redirect_uri = params.get("redirect_uri")
        # Never redirect to an address that isn't registered (RFC 6749 §4.1.2.1)
        if not client:
            raise BadRequest(self.env._("This application is not registered."))
        if redirect_uri not in client.redirect_uris.split():
            raise BadRequest(self.env._("This redirect URI is not registered."))
        try:
            # What auth="user" does, with the session locks other modules add to it.
            # Not set on the route because the answer to prompt=none must be an error
            # for the app, not a login page.
            self.env["ir.http"]._authenticate(SimpleNamespace(routing={"auth": "user"}))
            # auth_session_timeout ends the session without raising an error
            if not request.session.uid:
                raise SessionExpiredException("Session expired")
        except SessionExpiredException:
            if params.get("prompt") != "none":
                raise
            return self._redirect_to_app(params, error="login_required")
        error = self._get_authorize_error(client, params)
        if error:
            return self._redirect_to_app(params, error=error)
        codes = self.env["oidc.server.code"].sudo()
        code = codes._issue(
            client,
            self.env.user,
            redirect_uri,
            params.get("nonce"),
            params.get("code_challenge"),
        )
        _logger.info("User %s logged in to %s", self.env.uid, client.identifier)
        return self._redirect_to_app(params, code=code)

    @route(
        "/oidc/token",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def token(self, **_params):
        # Only the body: secrets are not allowed in the URL (RFC 6749 §2.3.1)
        form = request.httprequest.form
        client = self._authenticate_client(form)
        if not client:
            return self._json_response(
                {"error": "invalid_client"}, 401, authenticate='Basic realm="oidc"'
            )
        if form.get("grant_type") != "authorization_code":
            return self._json_response({"error": "unsupported_grant_type"}, 400)
        codes = self.env["oidc.server.code"].sudo()
        grant = codes._consume(
            client,
            form.get("code", ""),
            form.get("redirect_uri"),
            form.get("code_verifier", ""),
        )
        # Returned, not raised: raising would undo the deletion of the code
        if not grant or not client._is_user_allowed(grant["user"]):
            return self._json_response({"error": "invalid_grant"}, 400)
        return self._json_response(
            {
                "access_token": hash_sign(
                    self.env(su=True),
                    ACCESS_TOKEN_SCOPE,
                    grant["user"].id,
                    expiration=timedelta(seconds=TOKEN_LIFETIME),
                ),
                "token_type": "Bearer",
                "expires_in": TOKEN_LIFETIME,
                "id_token": client._get_id_token(grant["user"], grant["nonce"]),
            }
        )

    @route(
        "/oidc/userinfo",
        type="http",
        auth="public",
        methods=["GET", "POST"],
        csrf=False,
        readonly=True,
        save_session=False,
    )
    def userinfo(self):
        token = self._get_authorization("bearer")
        if not token:
            return self._json_response({}, 401, authenticate="Bearer")
        try:
            user_id = verify_hash_signed(self.env(su=True), ACCESS_TOKEN_SCOPE, token)
        except ValueError:
            user_id = None
        user = self.env["res.users"].sudo().browse(user_id).exists()
        clients = self.env["oidc.server.client"]
        if not clients._is_user_allowed(user):
            return self._json_response(
                {"error": "invalid_token"},
                401,
                authenticate='Bearer error="invalid_token"',
            )
        return self._json_response(clients._get_claims(user))

    def _get_client(self, identifier):
        clients = self.env["oidc.server.client"].sudo()
        return clients.search([("identifier", "=", identifier)])

    def _get_authorize_error(self, client, params):
        """Return the error code for the app, or None if the user can log in."""
        challenge = params.get("code_challenge", "")
        challenge_method = params.get("code_challenge_method", "")
        if params.get("request"):
            return "request_not_supported"
        if params.get("request_uri"):
            return "request_uri_not_supported"
        if params.get("response_type") != "code":
            return "unsupported_response_type"
        if "openid" not in params.get("scope", "").split():
            return "invalid_scope"
        if challenge or challenge_method:
            valid_challenge = re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge)
            if challenge_method != "S256" or not valid_challenge:
                return "invalid_request"
        # There are no pages to log in again, give consent or choose an account
        if params.get("max_age") or params.get("prompt") not in (None, "", "none"):
            return "interaction_required"
        if not client._is_user_allowed(self.env.user):
            return "access_denied"
        return None

    def _redirect_to_app(self, params, **answer):
        """Send the user back to the app. Its redirect URI must be checked before."""
        redirect_uri = params["redirect_uri"]
        if params.get("state"):
            answer["state"] = params["state"]
        separator = "&" if "?" in redirect_uri else "?"
        return request.redirect(
            f"{redirect_uri}{separator}{urlencode(answer)}", local=False
        )

    def _authenticate_client(self, form):
        """Return the app if its id and secret are correct."""
        basic = self._get_authorization("basic")
        if basic:
            try:
                credentials = base64.b64decode(basic).decode()
            except ValueError:
                return None
            identifier, _, secret = credentials.partition(":")
            # Both are encoded a second time, as in a form (RFC 6749 §2.3.1)
            identifier, secret = unquote_plus(identifier), unquote_plus(secret)
        else:
            identifier, secret = form.get("client_id"), form.get("client_secret", "")
        client = self._get_client(identifier)
        return client if client._check_secret(secret) else None

    def _get_authorization(self, scheme):
        """Return what follows "Basic" or "Bearer" in the Authorization header."""
        header = request.httprequest.headers.get("Authorization", "")
        header_scheme, _, credentials = header.partition(" ")
        return credentials.strip() if header_scheme.lower() == scheme else ""

    def _json_response(self, data, status=200, authenticate=None):
        """Return an answer that must not be cached, since it can hold tokens."""
        headers = {"Cache-Control": "no-store"}
        if authenticate:
            headers["WWW-Authenticate"] = authenticate
        return request.make_json_response(data, headers, status=status)
