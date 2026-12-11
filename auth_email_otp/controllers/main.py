# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import http
from odoo.exceptions import AccessDenied
from odoo.http import request
from odoo.http.session import authenticate
from odoo.tools import config

from odoo.addons.web.controllers.home import Home

from ..models.auth_email_otp import enabled, get_param, sending_codes
from ..models.res_users import (
    CREDENTIAL_TYPE,
    LOGIN_ROUTE,
    RateLimited,
    remote_addr,
    warn_send_job_down,
)


class AuthEmailOtpHome(Home):
    @http.route(
        LOGIN_ROUTE,
        type="http",
        auth="public",
        methods=["GET", "POST"],
        readonly=False,
        sitemap=False,
        # As /web/login/totp: the website layout, without a language prefix.
        website=True,
        multilang=False,
        captcha="email_otp_login",
    )
    def web_login_email_otp(self, redirect=None, login=None, email_otp_code=None, **kw):
        if not enabled(request.env):
            return request.redirect_query(
                "/web/login", {"redirect": redirect} if redirect else {}
            )
        if request.httprequest.method == "GET" and request.session.uid:
            return request.redirect(self._login_redirect(request.session.uid, redirect))

        values = {
            "step": "email",
            "login": (login or "").strip(),
            "redirect": redirect,
            "validity": get_param(request.env, "validity_minutes"),
            # As web_login.
            "disable_database_manager": not config["list_db"],
        }
        if request.httprequest.method == "POST" and not values["login"]:
            values["error"] = request.env._("Please enter your email or login.")
        elif request.httprequest.method == "POST":
            if email_otp_code is not None:
                values["step"] = "code"
                credential = {
                    "type": CREDENTIAL_TYPE,
                    "login": values["login"],
                    "email_otp_code": email_otp_code,
                }
                try:
                    auth_info = authenticate(request.session, request.env, credential)
                except RateLimited as e:
                    values["error"] = e.args[0]
                except AccessDenied:
                    values["error"] = request.env._(
                        "This code is wrong or has expired."
                    )
                else:
                    return request.redirect(
                        self._login_redirect(auth_info["uid"], redirect=redirect)
                    )
            elif not sending_codes(request.env):
                warn_send_job_down(request.env)
                values["error"] = request.env._(
                    "Login codes cannot be sent right now. Please log in with "
                    "your password."
                )
            else:
                try:
                    request.env["res.users"].sudo()._auth_email_otp_request(
                        values["login"]
                    )
                except RateLimited as e:
                    values["error"] = e.args[0]
                else:
                    values["step"] = "code"
        response = request.render("auth_email_otp.login", values)
        # As web_login.
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        return response

    @http.route(
        "/web/session/identity/email_otp",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
        check_identity=False,
    )
    def identity_email_otp(self):
        """Email the current user a code to confirm their identity.

        :return: the masked address the code went to
        """
        return request.env.user.sudo()._auth_email_otp_send_identity_code(remote_addr())
