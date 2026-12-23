# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Sign in to a native app (iOS, Android) with a Google account.

The app signs in at Google (Google Sign-In SDK, or OAuth with PKCE in the system's
sign-in sheet) and sends the ID token Google gave it. The server checks it (signature,
issuer, the configured client ids, expiry, verified email) and signs in the account of
that Google account, the same one the website's "Sign in with Google" uses (module
``auth_oauth``): it starts an Odoo session like ``/web/session/authenticate``, so the
app gets the session cookie.
"""

import logging
import secrets

import requests

from odoo import http
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.tools.sql import escape_like_value

from odoo.addons.auth_native_app_base.controllers.main import (
    NativeAppController,
    params,
    rate_limit,
    split_list,
)

from .. import google_id_token

_logger = logging.getLogger(__name__)

CLIENT_IDS_PARAM = "auth_oauth_google_app.client_ids"


class PasswordRequired(AccessDenied):
    """The Google account belongs to an internal user: the app asks for the account's
    password and sends the ID token again, with it."""


class AppGoogleSignin(NativeAppController):
    @http.route(
        "/auth_oauth_google_app/signin",
        type="jsonrpc",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def google_signin(self, id_token, password=None):
        """Signs in (or signs up) the Google account of ``id_token``. Returns the
        session info, like /web/session/authenticate.

        Internal users also need their ``password``: without it the answer is
        ``PasswordRequired``. Google alone must not open an account with backend
        rights, and Odoo still asks for their second factor."""
        rate_limit("signin")
        claims = self._verify_id_token(id_token)
        user = self._google_user(claims)

        if user._is_portal():
            # Odoo's OAuth credential: a one-time secret on the user, checked by
            # auth_oauth's _check_credentials.
            token = secrets.token_urlsafe(32)
            user.oauth_access_token = token
            credential = {"login": user.login, "token": token, "type": "oauth_token"}
        elif not password:
            raise PasswordRequired(
                request.env._(
                    "This is a staff account. Please confirm the sign-in with Google "
                    "with your password."
                )
            )
        else:
            # A wrong password raises AccessDenied, with Odoo's login cooldown.
            credential = {"login": user.login, "password": password, "type": "password"}
        result = self._app_session_response(credential)
        if not result["uid"]:
            return result
        if not user.oauth_uid:
            # The password confirmed it: from now on the link finds the account.
            self._link_google(user, claims)
        _logger.info("User %s signed in to the app with Google", user.id)
        return result

    def _verify_id_token(self, id_token):
        audiences = split_list(params().get_str(CLIENT_IDS_PARAM))
        if not audiences:
            raise UserError(request.env._("Signing in with Google is not set up."))
        try:
            claims = google_id_token.verify(id_token, audiences)
        except google_id_token.TokenError as error:
            _logger.info(
                "Google sign-in rejected from %s: %s",
                request.httprequest.remote_addr,
                error,
            )
            raise AccessDenied(
                request.env._("Signing in with Google failed. Please try again.")
            ) from error
        except requests.RequestException as error:
            _logger.warning("Google's signing keys could not be loaded: %s", error)
            raise UserError(
                request.env._("Google can't be reached right now. Please try again.")
            ) from error
        if not claims.get("email") or claims.get("email_verified") not in (
            True,
            "true",
        ):
            raise AccessDenied(
                request.env._("Your Google account has no confirmed email address.")
            )
        return claims

    def _google_user(self, claims):
        """The account of the Google account: the one linked to it, else the account
        with its email address, else a new portal account. A portal account is linked
        now; an internal account only once its password is checked."""
        Users = request.env["res.users"].sudo()
        provider = request.env.ref("auth_oauth.provider_google").sudo()
        subject = claims["sub"]
        email = claims["email"].strip()

        user = Users.search(
            [("oauth_provider_id", "=", provider.id), ("oauth_uid", "=", subject)],
            limit=1,
        )
        if user:
            return user

        # Logins keep the case they were typed in; Google's addresses are lower case.
        user = Users.search([("login", "=ilike", escape_like_value(email))], limit=2)
        if len(user) > 1:
            user = user.filtered(lambda u: u.login == email)
        if user:
            # Google confirmed the address, so it is the same person.
            if user.oauth_uid and (
                user.oauth_provider_id != provider or user.oauth_uid != subject
            ):
                raise AccessDenied(
                    request.env._(
                        "This account is linked to another login. Please sign in "
                        "with your password."
                    )
                )
            if user._is_portal():
                self._link_google(user, claims)
            return user

        return self._create_google_user(claims, provider, email)

    def _link_google(self, user, claims):
        provider = request.env.ref("auth_oauth.provider_google").sudo()
        user.sudo().write(
            {"oauth_provider_id": provider.id, "oauth_uid": claims["sub"]}
        )
        _logger.info("User %s linked to a Google account", user.id)

    def _create_google_user(self, claims, provider, email):
        """A new portal account for the Google account, like the website's signup
        (signup must be open)."""
        user = self._app_create_user(
            {
                "name": (claims.get("name") or "").strip() or email,
                "login": email,
                "email": email,
                "oauth_provider_id": provider.id,
                "oauth_uid": claims["sub"],
            }
        )
        _logger.info("Account %s created from the app with Google", user.id)
        return user
