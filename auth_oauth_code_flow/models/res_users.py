# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import json
import logging
from urllib.parse import parse_qs

import requests

from odoo import api, models
from odoo.exceptions import AccessDenied
from odoo.http import request

from ..utils import pop_transaction, select_verified_email

_logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10


class ResUsers(models.Model):
    _inherit = "res.users"

    # ------------------------------------------------------------------
    # Token exchange
    # ------------------------------------------------------------------
    @api.model
    def _auth_oauth_code_flow_state_nonce(self, params):
        try:
            state = json.loads(params.get("state") or "{}")
        except (ValueError, TypeError):
            return None
        return state.get("n") if isinstance(state, dict) else None

    @api.model
    def _auth_oauth_code_flow_parse_token_response(self, response):
        """Parse a JSON or URL-encoded token response into a dict (or None)."""
        text = response.text or ""
        content_type = (response.headers.get("Content-Type") or "").lower()
        if "json" in content_type or text.lstrip().startswith("{"):
            try:
                data = json.loads(text)
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
        if "=" in text:
            return {k: v[0] for k, v in parse_qs(text).items() if v}
        return None

    @api.model
    def _auth_oauth_code_flow_get_access_token(self, oauth_provider, params):
        """Exchange the authorization code for an access token.

        Raises AccessDenied on any problem. Secrets, codes and tokens are
        never logged.
        """
        code = params.get("code")
        if not code or not isinstance(code, str):
            _logger.error("OAuth2 callback without authorization code.")
            raise AccessDenied()
        if not oauth_provider.code_flow_token_endpoint:
            _logger.error("Provider %s has no token endpoint.", oauth_provider.id)
            raise AccessDenied()
        session = getattr(request, "session", None)
        if session is None:
            _logger.error("OAuth2 code flow requires an HTTP session.")
            raise AccessDenied()
        # state/nonce binding: single use, bound to this browser session
        transaction = pop_transaction(
            session,
            oauth_provider.id,
            self._auth_oauth_code_flow_state_nonce(params),
        )
        if transaction is None:
            _logger.error("Unknown, replayed or expired OAuth2 authorization state.")
            raise AccessDenied()
        verifier = transaction.get("verifier")
        if oauth_provider.use_pkce and not verifier:
            _logger.error("PKCE is enabled but no code verifier was found.")
            raise AccessDenied()

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": oauth_provider.client_id,
            "redirect_uri": request.httprequest.url_root + "auth_oauth/signin",
        }
        if verifier:
            data["code_verifier"] = verifier
        auth = None
        method = oauth_provider.token_endpoint_auth_method
        if oauth_provider.code_flow_client_secret:
            if method == "client_secret_post":
                data["client_secret"] = oauth_provider.code_flow_client_secret
            elif method == "client_secret_basic":
                auth = (
                    oauth_provider.client_id,
                    oauth_provider.code_flow_client_secret,
                )
        try:
            response = requests.post(
                oauth_provider.code_flow_token_endpoint,
                data=data,
                headers={"Accept": "application/json"},
                auth=auth,
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as e:
            _logger.error("Token endpoint request failed: %s", type(e).__name__)
            raise AccessDenied() from e
        payload = self._auth_oauth_code_flow_parse_token_response(response)
        if not response.ok:
            _logger.error(
                "Token endpoint returned HTTP %s (error=%s).",
                response.status_code,
                (payload or {}).get("error"),
            )
            raise AccessDenied()
        if payload is None:
            _logger.error("Token endpoint returned an unparsable response.")
            raise AccessDenied()
        if payload.get("error"):
            # e.g. GitHub answers HTTP 200 with {"error": "bad_verification_code"}
            _logger.error("Token endpoint error: %s", payload.get("error"))
            raise AccessDenied()
        access_token = payload.get("access_token")
        if not access_token or not isinstance(access_token, str):
            _logger.error("No access_token in token response.")
            raise AccessDenied()
        return access_token

    @api.model
    def auth_oauth(self, provider, params):
        oauth_provider = self.env["auth.oauth.provider"].browse(provider)
        if not oauth_provider.use_code_flow:
            return super().auth_oauth(provider, params)
        access_token = self._auth_oauth_code_flow_get_access_token(
            oauth_provider, params
        )
        # Overwrite anything the caller put in the query string; an id_token
        # (if any) is deliberately ignored: this flow never validates JWTs.
        params = dict(params, access_token=access_token)
        # Hand over to the standard Odoo OAuth process, which calls
        # _auth_oauth_validate / _auth_oauth_signin below.
        return super().auth_oauth(provider, params)

    # ------------------------------------------------------------------
    # Identity retrieval
    # ------------------------------------------------------------------
    @api.model
    def _auth_oauth_code_flow_get_json(self, endpoint, access_token):
        """GET ``endpoint`` with a Bearer token. Returns parsed JSON or None."""
        try:
            response = requests.get(
                endpoint,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as e:
            _logger.warning("Request to %s failed: %s", endpoint, type(e).__name__)
            return None
        if not response.ok:
            _logger.warning("%s returned HTTP %s.", endpoint, response.status_code)
            return None
        try:
            return response.json()
        except ValueError:
            _logger.warning("%s returned invalid JSON.", endpoint)
            return None

    @api.model
    def _auth_oauth_validate(self, provider, access_token):
        oauth_provider = self.env["auth.oauth.provider"].browse(provider)
        if not oauth_provider.use_code_flow:
            # other providers keep Odoo's behaviour, including the global
            # auth_oauth.authorization_header parameter
            return super()._auth_oauth_validate(provider, access_token)
        if not oauth_provider.validation_endpoint:
            _logger.error("Provider %s has no validation endpoint.", provider)
            raise AccessDenied()
        validation = self._auth_oauth_code_flow_get_json(
            oauth_provider.validation_endpoint, access_token
        )
        if not isinstance(validation, dict) or validation.get("error"):
            _logger.error("Invalid user information response.")
            raise AccessDenied()
        try:
            validation = oauth_provider._code_flow_map_token_values(validation)
        except ValueError as e:
            _logger.error("Invalid token map on provider %s.", provider)
            raise AccessDenied() from e
        subject = next(
            filter(None, (validation.get(k) for k in ("sub", "id", "user_id"))), None
        )
        if not subject:
            _logger.error("No user id in user information response.")
            raise AccessDenied()
        validation["user_id"] = str(subject)

        email = validation.get("email")
        email = email.strip() if isinstance(email, str) else None
        if not email and oauth_provider.email_endpoint:
            email = self._auth_oauth_code_flow_fetch_email(oauth_provider, access_token)
        # never leave empty values behind: core uses dict.get(key, default)
        if email:
            validation["email"] = email
        else:
            validation.pop("email", None)
        if not validation.get("name"):
            validation.pop("name", None)
        return validation

    @api.model
    def _auth_oauth_code_flow_fetch_email(self, oauth_provider, access_token):
        """Best effort: any failure just means "no email", never a denial."""
        entries = self._auth_oauth_code_flow_get_json(
            oauth_provider.email_endpoint, access_token
        )
        return select_verified_email(entries)

    @api.model
    def _generate_signup_values(self, provider, validation, params):
        values = super()._generate_signup_values(provider, validation, params)
        oauth_provider = self.env["auth.oauth.provider"].browse(provider)
        if not oauth_provider.use_code_flow or validation.get("email"):
            return values
        # No real email. Core would use its "provider_X_user_Y" placeholder as
        # login *and* email. Keep the provider username as login and leave the
        # email key out entirely: an explicit empty "email" would overwrite the
        # address of an invited user in auth_signup's token branch.
        values.pop("email", None)
        username = validation.get("login")
        if username:
            values["login"] = str(username)
            values["name"] = validation.get("name") or str(username)
        return values

    @api.model
    def signup(self, values, token=None):
        """Stop auth_signup from turning the login into the email address.

        ``auth_signup`` does ``email = values.get("email") or values.get("login")``
        when creating a user (with or without invitation token). For users
        coming from the OAuth2 code flow without a verified email, undo that,
        and keep the invited partner's own address when there is one. Every
        other call is passed through untouched.
        """
        provider_id = values.get("oauth_provider_id")
        provider = self.env["auth.oauth.provider"].browse(provider_id or [])
        if not provider.use_code_flow or values.get("email"):
            return super().signup(values, token)
        # the token is invalidated by super(): read the invited address first
        invited_email = False
        if token:
            # raises the same UserError as auth_signup for an invalid token
            partner = self.env["res.partner"]._signup_retrieve_partner(token)
            invited_email = partner.email
        result = super().signup(values, token)
        # Since Odoo 18, signup() returns (login, password), whatever its
        # docstring says; the caller unpacks two values
        login = result[0]
        user = self.sudo().search([("login", "=", login)], limit=1)
        if user:
            if invited_email:
                if user.email != invited_email:
                    user.write({"email": invited_email})
            elif user.email == login:
                # exactly the value auth_signup fabricated from the login
                user.write({"email": False})
        return result
