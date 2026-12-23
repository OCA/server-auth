# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).
from odoo import api, models
from odoo.http import request, root


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _authenticate(cls, endpoint):
        res = super()._authenticate(endpoint=endpoint)
        if (
            request
            and request.session
            and request.session.uid
            and not request.env["res.users"].browse(request.session.uid)._is_public()
        ):
            request.env.user._auth_timeout_check()
            if not request.session.uid:
                request.env = api.Environment(
                    request.env.cr, None, request.session.context
                )
                # Now, or the login form would have the CSRF token of the old session
                root.session_store.rotate(request.session, request.env)
                res = super()._authenticate(endpoint=endpoint)
        return res
