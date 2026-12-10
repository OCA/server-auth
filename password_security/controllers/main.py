# Copyright 2015 LasLabs Inc.
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

import logging

from werkzeug.exceptions import BadRequest

from odoo import http
from odoo.http import request
from odoo.http.session import logout

from odoo.addons.auth_signup.controllers.main import AuthSignupHome
from odoo.addons.web.controllers.home import ensure_db

_logger = logging.getLogger(__name__)


class PasswordSecurityHome(AuthSignupHome):
    def do_signup(self, qcontext, *args, **kwargs):
        password = qcontext.get("password")
        # Preliminary checks only. ``request.env.user`` is the public user, or
        # whoever is logged in when opening someone else's reset link: it is
        # not the target account, so the contextual and history checks are
        # left to ``_set_password``, which runs on the target user on both
        # sign-up (create) and reset (write).
        user = request.env.user
        user._check_password_rules(password)
        user._check_password_common(password)
        return super().do_signup(qcontext, *args, **kwargs)

    @http.route()
    def web_login(self, *args, **kw):
        ensure_db()
        response = super().web_login(*args, **kw)
        if not request.params.get("login_success"):
            return response
        if not request.env.user:
            return response
        # Now, I'm an authenticated user
        # With 2FA there is a second step, and we would not be completely logged in
        if not (request.session.uid and request.env.user._password_has_expired()):
            return response
        # My password is expired, kick me out
        request.env.user.action_expire_password()
        logout(request.session, keep_db=True)
        request.params["login_success"] = False
        # res.users._login() loaded login_date into this env's cache before
        # _update_last_login() created the new res.users.log, so the cached
        # value is stale. _generate_signup_token() signs login_date into the
        # token, and a stale one is rejected as an invalid signup token.
        request.env.user.invalidate_recordset(["login_date", "log_ids"])
        redirect = request.env.user.partner_id._get_signup_url()
        return request.redirect(redirect)

    @http.route()
    def web_auth_signup(self, *args, **kw):
        """Try to catch all the possible exceptions not already handled
        in the parent method"""

        try:
            qcontext = self.get_auth_signup_qcontext()
        except Exception:  # noqa: BLE001
            raise BadRequest from None  # HTTPError: 400 Client Error: BAD REQUEST

        try:
            return super().web_auth_signup(*args, **kw)
        except Exception as e:  # noqa: BLE001
            # Here we catch any generic exception since UserError is already
            # handled in parent method web_auth_signup()
            qcontext["error"] = str(e)
            response = request.render("auth_signup.signup", qcontext)
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
            return response
