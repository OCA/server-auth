# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

"""What the native app modules share: the signed signup challenge, the attested keys,
creating app accounts like /web/signup and answering with a session like
/web/session/authenticate.

The platform modules (auth_signup_app_attest_ios, auth_signup_app_attest_android) and
the sign-in modules (auth_oauth_google_app, auth_signin_apple) extend
``NativeAppController``.
"""

import base64
import hashlib
import logging
import secrets
import time

from odoo import Command, http
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.http.session import authenticate
from odoo.tools.misc import consteq, hmac

from odoo.addons.auth_signup.controllers.main import AuthSignupHome
from odoo.addons.auth_signup.models.res_users import SignupError

from ..rate_limit import check_rate_limit

_logger = logging.getLogger(__name__)

CHALLENGE_SCOPE = "auth_native_app_base.challenge"
# Long enough to fill in the form after the challenge was fetched.
CHALLENGE_LIFETIME = 15 * 60
# Requests per IP address and window (seconds), per server process.
RATE_LIMITS = {
    "challenge": (30, 3600),
    "signup": (5, 3600),
    "signin": (20, 3600),
}


def now():
    """Wall-clock time of the challenges (a function, so tests can move it)."""
    return time.time()


def rate_limit(kind):
    """Counts a request of ``kind`` (see RATE_LIMITS) from this IP address."""
    check_rate_limit(f"auth_native_app_base.{kind}", *RATE_LIMITS[kind])


def params():
    return request.env["ir.config_parameter"].sudo()


def split_list(text):
    """The items of a comma separated system parameter."""
    return [item.strip() for item in (text or "").split(",") if item.strip()]


def client_data_hash(challenge, login, name):
    """What the app attests: the server's challenge and the account it signs up, so
    an attestation can't be reused for another challenge or another account. The app
    computes the same SHA-256 of the UTF-8 text."""
    return hashlib.sha256(f"{challenge}\n{login}\n{name}".encode()).digest()


class NativeAppController(http.Controller):
    # -- Signup challenge ------------------------------------------------------------

    def _check_signup_enabled(self):
        # The same switch as the website's signup ("Free sign up").
        if request.env["res.users"].sudo()._get_signup_invitation_scope() != "b2c":
            raise UserError(
                request.env._("Creating an account is not possible at the moment.")
            )

    def _sign_challenge(self, payload):
        return hmac(request.env(su=True), CHALLENGE_SCOPE, payload)

    def _check_challenge(self, challenge):
        """A challenge is "<timestamp>.<random>.<signature>", signed by this server."""
        try:
            timestamp, random_part, signature = str(challenge).split(".")
            issued = int(timestamp)
        except ValueError as error:
            raise AccessDenied(request.env._("Invalid signup request.")) from error
        if not consteq(signature, self._sign_challenge(f"{timestamp}.{random_part}")):
            raise AccessDenied(request.env._("Invalid signup request."))
        if not 0 <= now() - issued <= CHALLENGE_LIFETIME:
            raise UserError(
                request.env._("The signup request expired. Please try again.")
            )

    @http.route(
        "/auth_native_app_base/signup/challenge",
        type="jsonrpc",
        auth="public",
        website=True,
        methods=["POST"],
    )
    def signup_challenge(self):
        """A one-time value the app attests together with the account data. Nothing
        is stored: the challenge is signed and carries its own timestamp."""
        self._check_signup_enabled()
        rate_limit("challenge")
        payload = f"{int(now())}.{secrets.token_urlsafe(16)}"
        return {
            "challenge": f"{payload}.{self._sign_challenge(payload)}",
            "expires_in": CHALLENGE_LIFETIME,
        }

    def _check_signup_request(self, challenge):
        """The checks every attested signup starts with."""
        self._check_signup_enabled()
        rate_limit("signup")
        self._check_challenge(challenge)

    # -- Attested keys ---------------------------------------------------------------

    def _check_new_key(self, key_id):
        """``key_id`` (bytes) as stored; refuses a key that signed up an account
        before."""
        key_id_text = base64.b64encode(key_id).decode()
        if (
            request.env["auth.app.attest.key"]
            .sudo()
            .search_count([("key_id", "=", key_id_text)], limit=1)
        ):
            _logger.info("App signup with an already used attested key")
            raise AccessDenied(request.env._("Invalid signup request."))
        return key_id_text

    def _register_key(self, user, key_id_text, public_key, environment):
        return (
            request.env["auth.app.attest.key"]
            .sudo()
            .create(
                {
                    "key_id": key_id_text,
                    "public_key": base64.b64encode(public_key).decode(),
                    "environment": environment,
                    "user_id": user.id,
                }
            )
        )

    def _attested_signup(self, verified_key_id, public_key, environment, account):
        """Creates the account of a checked attestation and registers its key.

        :param account: dict with name, login, password and platform
        :return: what ``_app_signup_response`` returns"""
        key_id_text = self._check_new_key(verified_key_id)
        user = self._app_signup_create_user(
            account["name"], account["login"], account["password"], account["platform"]
        )
        self._register_key(user, key_id_text, public_key, environment)
        _logger.info(
            "Account created from the %s app (%s), user %s",
            account["platform"],
            environment,
            user.id,
        )
        return self._app_signup_response(user, account["password"])

    # -- Accounts --------------------------------------------------------------------

    def _app_signup_create_user(self, name, login, password, platform):
        """Creates the account like /web/signup: same checks (valid and unique
        email), same template user, with the password.

        Extension point: override to create the account in another state, for
        instance unconfirmed until the email address is verified."""
        qcontext = {
            "name": name,
            "login": login,
            "password": password,
            "confirm_password": password,
        }
        values = AuthSignupHome()._prepare_signup_values(qcontext, validate_email=True)
        return self._app_create_user(values, platform)

    def _app_create_user(self, values, platform=None):
        """A new portal account from ``values`` (as for ``res.users.signup``), if
        signup is open. Also used by the sign-in modules for accounts created from an
        identity provider. ``platform``: the app it signed up in, if any."""
        self._check_signup_enabled()
        values = dict(values)
        lang = request.env.context.get("lang")
        installed = [code for code, _name in request.env["res.lang"].get_installed()]
        if "lang" not in values and lang in installed:
            values["lang"] = lang
        Users = request.env["res.users"].sudo()
        try:
            with request.env.cr.savepoint():
                login, _password = Users.signup(values)
                user = Users.search(
                    Users._get_login_domain(login),
                    order=Users._get_login_order(),
                    limit=1,
                )
                self._make_app_user(user, platform)
        except (SignupError, AssertionError, ValueError) as error:
            _logger.warning("App signup failed: %s", error)
            raise UserError(request.env._("Could not create a new account.")) from error
        return user

    def _make_app_user(self, user, platform):
        """App accounts are portal users, whatever the signup template gives."""
        values = {"app_signup_platform": platform} if platform else {}
        if not user._is_portal():
            values["group_ids"] = [
                Command.set([request.env.ref("base.group_portal").id])
            ]
        if values:
            user.write(values)

    def _app_signup_response(self, user, password):
        """What the app gets once the account is created. Like the website's signup:
        the "account created" email is sent and the account is signed in.

        Extension point: override to answer differently, for instance to ask for an
        email confirmation code first."""
        template = request.env.ref(
            "auth_signup.mail_template_user_signup_account_created",
            raise_if_not_found=False,
        )
        if template:
            template.sudo().send_mail(user.id, force_send=True)
        return self._app_session_response(
            {"login": user.login, "password": password, "type": "password"}
        )

    # -- Sessions --------------------------------------------------------------------

    def _app_session_response(self, credential):
        """Starts a session like /web/session/authenticate and returns the session
        info, or ``{"uid": None}`` if a second factor is needed (which only the
        website can ask for)."""
        auth_info = authenticate(request.session, request.env, credential)
        if auth_info["uid"] != request.session.uid:
            return {"uid": None}
        return request.env["ir.http"].with_user(request.session.uid).session_info()
