# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Settings for client admission and CIMD auto-approval."""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .oauth_server_client import (
    AUTO_APPROVE_PARAM,
    LIMIT_PARAM,
    MAX_PENDING_CLIENTS,
    MAX_PENDING_PER_SOURCE,
    SOURCE_LIMIT_PARAM,
)


class ResConfigSettings(models.TransientModel):
    """Configure the optional policy independently of the base server."""

    _inherit = "res.config.settings"

    oauth_policy_max_pending_clients = fields.Integer(
        string="Maximum Pending Clients",
        default=MAX_PENDING_CLIENTS,
        config_parameter=LIMIT_PARAM,
    )
    oauth_policy_max_pending_per_source = fields.Integer(
        string="Maximum Pending Clients per Source",
        default=MAX_PENDING_PER_SOURCE,
        config_parameter=SOURCE_LIMIT_PARAM,
    )
    oauth_policy_cimd_auto_approve_domains = fields.Char(
        string="CIMD Auto-approval Domains",
        config_parameter=AUTO_APPROVE_PARAM,
        help="Comma-separated domains and their subdomains. "
        "Empty means no automatic approval.",
    )

    @api.constrains(
        "oauth_policy_max_pending_clients", "oauth_policy_max_pending_per_source"
    )
    def _check_pending_limits(self):
        """Require positive limits to avoid accidentally disabling protection."""
        for settings in self:
            if (
                min(
                    settings.oauth_policy_max_pending_clients,
                    settings.oauth_policy_max_pending_per_source,
                )
                <= 0
            ):
                raise ValidationError(_("Pending client limits must be positive."))
