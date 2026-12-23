# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AuthAppAttestKey(models.Model):
    """Android signups keep their attested Keystore key here too, so each key signs up
    one account only. For them ``key_id`` is the SHA-256 of the public key
    (SubjectPublicKeyInfo, DER, base64) and ``public_key`` that SubjectPublicKeyInfo."""

    _inherit = "auth.app.attest.key"

    environment = fields.Selection(
        selection_add=[
            ("android_tee", "Android (TEE)"),
            ("android_strongbox", "Android (StrongBox)"),
            ("android_software", "Android (emulator, not verified)"),
        ],
        ondelete={
            "android_tee": "cascade",
            "android_strongbox": "cascade",
            "android_software": "cascade",
        },
    )
