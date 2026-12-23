# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AuthAppAttestKey(models.Model):
    """iOS signups keep their App Attest key: ``key_id`` is the key identifier from
    DCAppAttestService (the SHA-256 of the public key) and ``public_key`` the
    uncompressed EC point."""

    _inherit = "auth.app.attest.key"

    environment = fields.Selection(
        selection_add=[
            ("ios_production", "iOS (production)"),
            ("ios_development", "iOS (development build)"),
        ],
        ondelete={"ios_production": "cascade", "ios_development": "cascade"},
    )
