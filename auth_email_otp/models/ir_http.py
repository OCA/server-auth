# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import time

from odoo import models
from odoo.http import request
from odoo.http.session import get_device


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _check_identity(cls, credential):
        """On a new device, core asks for a second method after the first
        when a user has several. A password and a code are two ways to give
        the first factor: either one confirms the identity."""
        result = super()._check_identity(credential)
        if not (
            credential
            and result
            and result.get("mfa")
            and request.env.user._auth_email_otp_one_factor()
        ):
            return result
        # As core does once the identity is confirmed.
        session = request.session
        session.pop("identity-check-1fa", None)
        session["identity-check-last"] = time.time()
        get_device(session, request)["trusted"] = True
        session.is_dirty = True
        return None
