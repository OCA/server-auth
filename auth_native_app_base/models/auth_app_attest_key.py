# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AuthAppAttestKey(models.Model):
    """An attested key of an app installation that signed up an account.

    Each key may sign up one account only: a second signup with the same attestation
    is rejected. The public key is kept to verify assertions of the same installation
    later. The platform modules add their values to ``environment``.
    """

    _name = "auth.app.attest.key"
    _description = "App Attest Key"
    _rec_name = "key_id"
    _order = "create_date desc"

    key_id = fields.Char(
        required=True,
        readonly=True,
        index=True,
        help="Identifier of the attested key (base64): the SHA-256 of its public key.",
    )
    public_key = fields.Char(readonly=True, help="Attested public key (base64).")
    environment = fields.Selection(
        selection=[],
        required=True,
        readonly=True,
        help="The platform and kind of attestation the key was checked with.",
    )
    user_id = fields.Many2one(
        "res.users",
        string="Signed up user",
        readonly=True,
        ondelete="cascade",
    )

    _key_id_uniq = models.Constraint(
        "UNIQUE(key_id)", "This attested key has already been used."
    )
