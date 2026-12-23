# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""Sign in with Apple, in a native iOS app and on the website.

App: the app signs in with Apple's native sheet (AuthenticationServices) and sends the
identity token, its nonce and the authorization code. The server checks the token
(signature, issuer, the app's bundle id, expiry, nonce) and signs in the account of
that Apple ID, like /web/session/authenticate, so the app gets the session cookie.

Website: "Sign in with Apple" on the login page goes to Apple
(/auth_signin_apple/authorize), which posts the result back to /auth_signin_apple/signin
(response_mode=form_post). That is a
cross-site POST: the session cookie isn't sent with it, so the state of the sign-in
travels in a cookie of its own (SameSite=None), and the sign-in starts a new session.

The account: the one linked to the Apple ID, else the portal account with the email
address Apple confirmed (now linked), else a new portal account.
"""

import base64
import binascii
import json
import logging
import secrets

import requests
import werkzeug.urls

from odoo import http
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.http.session import authenticate
from odoo.tools.misc import consteq, hmac
from odoo.tools.sql import escape_like_value

from odoo.addons.auth_native_app_base.controllers.main import (
    NativeAppController,
    params,
    rate_limit,
    split_list,
)
from odoo.addons.auth_oauth.controllers.main import OAuthLogin
from odoo.addons.web.controllers.utils import _get_login_redirect_url

from .. import apple_id

_logger = logging.getLogger(__name__)

PARAM = "auth_signin_apple."
STATE_COOKIE = "auth_signin_apple_state"
STATE_COOKIE_PATH = "/auth_signin_apple"
STATE_LIFETIME = 600
NONCE_SCOPE = "auth_signin_apple.nonce"
SESSION_ERROR = "auth_signin_apple_error"


def _services_id():
    return (params().get_str(PARAM + "services_id") or "").strip()


def _web_redirect_uri():
    return request.httprequest.url_root.rstrip("/") + "/auth_signin_apple/signin"


def _local_path(url):
    """Only paths of this site, no //host or scheme: no open redirect."""
    url = str(url or "")
    if not url.startswith("/") or url.startswith("//") or "\\" in url:
        return "/my"
    return url


class AppleSignin(NativeAppController):
    # -- App -------------------------------------------------------------------------

    @http.route(
        "/auth_signin_apple/app/signin",
        type="jsonrpc",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def app_apple_signin(
        self,
        identity_token,
        nonce,
        authorization_code=None,
        given_name=None,
        family_name=None,
    ):
        """Signs in (or signs up) the Apple ID of ``identity_token``. ``nonce`` is the
        app's random nonce; Apple's token carries its SHA-256. The name is only sent
        by Apple at the first sign-in. Returns the session info, like
        /web/session/authenticate."""
        rate_limit("signin")
        audiences = split_list(params().get_str(PARAM + "app_client_ids"))
        if not audiences or not nonce:
            raise UserError(request.env._("Signing in with Apple is not set up."))
        claims = self._verify(identity_token, audiences, apple_id.nonce_hash(nonce))
        name = " ".join(
            part.strip() for part in (given_name, family_name) if part and part.strip()
        )
        user = self._apple_user(claims, name, platform="ios")
        self._keep_refresh_token(user, authorization_code, claims["aud"])
        result = self._app_session_response(self._apple_credential(user))
        if result["uid"]:
            _logger.info("User %s signed in to the app with Apple", user.id)
        return result

    # -- Website ---------------------------------------------------------------------

    @http.route(
        "/auth_signin_apple/authorize", type="http", auth="public", website=True
    )
    def web_apple_authorize(self, redirect=None):
        """Goes to Apple's sign-in page, which comes back to
        /auth_signin_apple/signin."""
        services_id = _services_id()
        if not services_id:
            return request.redirect("/web/login")
        state = secrets.token_urlsafe(24)
        params = {
            "client_id": services_id,
            "redirect_uri": _web_redirect_uri(),
            "response_type": "code id_token",
            "response_mode": "form_post",
            "scope": "name email",
            "state": state,
            "nonce": self._web_nonce(state),
        }
        response = request.redirect(
            f"{apple_id.AUTHORIZE_URL}?{werkzeug.urls.url_encode(params)}",
            local=False,
        )
        cookie = json.dumps({"s": state, "r": _local_path(redirect)})
        response.set_cookie(
            STATE_COOKIE,
            base64.urlsafe_b64encode(cookie.encode()).decode(),
            max_age=STATE_LIFETIME,
            path=STATE_COOKIE_PATH,
            secure=True,
            httponly=True,
            samesite="None",
        )
        return response

    @http.route(
        "/auth_signin_apple/signin",
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=False,  # Apple posts it; the state cookie stands in for the CSRF token
    )
    def web_apple_signin(self, state=None, id_token=None, code=None, user=None, **kw):
        """Apple's answer (form_post): signs in the Apple ID, then goes on to the page
        the visitor came from."""
        saved = self._read_state_cookie()
        if kw.get("error"):
            # "user_cancelled_authorize": closed by the visitor, nothing to say.
            if kw["error"] != "user_cancelled_authorize":
                _logger.info("Apple sign-in on the website failed: %s", kw["error"])
                request.session[SESSION_ERROR] = request.env._(
                    "Signing in with Apple failed. Please try again."
                )
            return self._web_done(request.redirect("/web/login"))
        try:
            rate_limit("signin")
            if not saved or not state or not consteq(str(saved["s"]), str(state)):
                _logger.info(
                    "Apple sign-in from %s with a missing or wrong state",
                    request.httprequest.remote_addr,
                )
                raise AccessDenied(
                    request.env._("Signing in with Apple failed. Please try again.")
                )
            services_id = _services_id()
            if not services_id:
                raise UserError(request.env._("Signing in with Apple is not set up."))
            claims = self._verify(id_token, [services_id], self._web_nonce(state))
            name = self._web_name(user)
            account = self._apple_user(claims, name)
            self._keep_refresh_token(
                account, code, services_id, redirect_uri=_web_redirect_uri()
            )
            auth_info = authenticate(
                request.session, request.env, self._apple_credential(account)
            )
        except (AccessDenied, UserError) as error:
            request.session[SESSION_ERROR] = str(error.args[0] if error.args else "")
            return self._web_done(request.redirect("/web/login"))
        _logger.info("User %s signed in on the website with Apple", account.id)
        target = _get_login_redirect_url(auth_info["uid"], saved["r"])
        return self._web_done(request.redirect(target))

    def _web_nonce(self, state):
        return hmac(request.env(su=True), NONCE_SCOPE, state)

    def _read_state_cookie(self):
        value = request.httprequest.cookies.get(STATE_COOKIE)
        if not value:
            return None
        try:
            saved = json.loads(base64.urlsafe_b64decode(value.encode()))
        except (ValueError, binascii.Error):
            return None
        if not isinstance(saved, dict) or not saved.get("s"):
            return None
        saved["r"] = _local_path(saved.get("r"))
        return saved

    def _web_done(self, response):
        response.delete_cookie(
            STATE_COOKIE, path=STATE_COOKIE_PATH, secure=True, samesite="None"
        )
        return response

    def _web_name(self, user_json):
        """The name Apple sends (only at the first sign-in) in the "user" field."""
        try:
            data = json.loads(user_json or "{}")
        except ValueError:
            return ""
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, dict):
            return ""
        return " ".join(
            str(name.get(part) or "").strip()
            for part in ("firstName", "lastName")
            if str(name.get(part) or "").strip()
        )

    # -- Shared ----------------------------------------------------------------------

    def _verify(self, token, audiences, nonce):
        try:
            return apple_id.verify(token, audiences, nonce=nonce)
        except apple_id.TokenError as error:
            _logger.info(
                "Apple sign-in rejected from %s: %s",
                request.httprequest.remote_addr,
                error,
            )
            raise AccessDenied(
                request.env._("Signing in with Apple failed. Please try again.")
            ) from error
        except requests.RequestException as error:
            _logger.warning("Apple's signing keys could not be loaded: %s", error)
            raise UserError(
                request.env._("Apple can't be reached right now. Please try again.")
            ) from error

    def _apple_credential(self, user):
        """Odoo's OAuth credential (auth_oauth): a one-time secret on the user,
        checked by auth_oauth's _check_credentials."""
        token = secrets.token_urlsafe(32)
        user.sudo().oauth_access_token = token
        return {"login": user.login, "token": token, "type": "oauth_token"}

    def _keep_refresh_token(self, user, code, client_id, redirect_uri=None):
        """The first sign-in's code gives the refresh token that revoking needs."""
        if code and not user.sudo().apple_refresh_token:
            user._apple_store_code(code, client_id, redirect_uri)

    def _apple_user(self, claims, name, platform=None):
        """The account of the Apple ID: the one linked to it, else the portal account
        with its email address (now linked), else a new portal account, marked with
        the app (``platform``) it was created in, if any."""
        Users = request.env["res.users"].sudo()
        subject = claims["sub"]
        user = Users.search([("apple_uid", "=", subject)], limit=1)
        if user:
            return user

        email = str(claims.get("email") or "").strip()
        if not email or claims.get("email_verified") not in (True, "true"):
            raise AccessDenied(
                request.env._("Your Apple ID has no confirmed email address.")
            )
        # Logins keep the case they were typed in; Apple's addresses are lower case.
        user = Users.search([("login", "=ilike", escape_like_value(email))], limit=2)
        if len(user) > 1:
            user = user.filtered(lambda u: u.login == email)
        if user:
            # Apple confirmed the address, so it is the same person. Internal users
            # keep signing in with their password (and second factor).
            if not user._is_portal():
                raise AccessDenied(
                    request.env._(
                        "This account can't sign in with Apple. Please sign in with "
                        "your password."
                    )
                )
            user.apple_uid = subject
            _logger.info("User %s linked to an Apple ID", user.id)
            return user

        return self._create_apple_user(subject, email, name, platform)

    def _create_apple_user(self, subject, email, name, platform=None):
        """A new portal account for the Apple ID, like the website's signup (signup
        must be open)."""
        user = self._app_create_user(
            {
                "name": name or email.split("@")[0],
                "login": email,
                "email": email,
                "apple_uid": subject,
            },
            platform,
        )
        _logger.info("Account %s created with Apple", user.id)
        return user


class AppleLogin(OAuthLogin):
    """The "Sign in with Apple" button with the other login options."""

    def _apple_auth_btns(self):
        if not _services_id():
            return []
        redirect = request.params.get("redirect") or "/my"
        return [
            {
                "auth_link": "/auth_signin_apple/authorize?"
                + werkzeug.urls.url_encode({"redirect": _local_path(redirect)}),
                "css_class": "fa fa-fw fa-apple",
                "body": request.env._("Sign in with Apple"),
            }
        ]

    @http.route()
    def web_login(self, *args, **kw):
        response = super().web_login(*args, **kw)
        if response.is_qweb:
            response.qcontext["apple_auth_btns"] = self._apple_auth_btns()
            error = request.session.pop(SESSION_ERROR, None)
            if error:
                response.qcontext["error"] = error
        return response

    def get_auth_signup_qcontext(self):
        result = super().get_auth_signup_qcontext()
        result["apple_auth_btns"] = self._apple_auth_btns()
        return result
