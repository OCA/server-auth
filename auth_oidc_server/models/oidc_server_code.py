# Copyright 2026 Vortex Dimensión Digital
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import hashlib
import secrets
from datetime import timedelta

from odoo import api, fields, models

from .oidc_server_client import b64url, sha256_hex

CODE_LIFETIME = timedelta(seconds=60)


class OidcServerCode(models.Model):
    _name = "oidc.server.code"
    _description = "OpenID Connect Authorization Code"

    code_hash = fields.Char(required=True)
    client_id = fields.Many2one("oidc.server.client", required=True, ondelete="cascade")
    user_id = fields.Many2one("res.users", required=True, ondelete="cascade")
    redirect_uri = fields.Char(required=True)
    nonce = fields.Char()
    code_challenge = fields.Char()

    @api.model
    def _issue(self, client, user, redirect_uri, nonce, code_challenge):
        """Return a new code for this login."""
        code = secrets.token_urlsafe(32)
        self.create(
            {
                "code_hash": sha256_hex(code),
                "client_id": client.id,
                "user_id": user.id,
                "redirect_uri": redirect_uri,
                "nonce": nonce,
                "code_challenge": code_challenge,
            }
        )
        return code

    @api.model
    def _consume(self, client, code, redirect_uri, code_verifier):
        """Delete the code and return its user and nonce, or None if it isn't valid."""
        record = self.search(
            [
                ("code_hash", "=", sha256_hex(code)),
                ("client_id", "=", client.id),
                ("create_date", ">", self.env.cr.now() - CODE_LIFETIME),
            ]
        )
        if not record:
            return None
        grant = {"user": record.user_id, "nonce": record.nonce}
        same_uri = record.redirect_uri == redirect_uri
        valid = same_uri and record._check_pkce(code_verifier)
        # Deleted even if it isn't valid: a code can be tried only once.
        # If the same code is used twice at once, PostgreSQL makes the second request
        # fail here. Odoo then retries it, and the code is no longer found.
        record.unlink()
        return grant if valid else None

    def _check_pkce(self, code_verifier):
        if not self.code_challenge:
            # A verifier without a challenge must fail too (RFC 9700 §2.1.1)
            return not code_verifier
        code_verifier_hash = hashlib.sha256(code_verifier.encode()).digest()
        return b64url(code_verifier_hash) == self.code_challenge

    @api.autovacuum
    def _gc_codes(self):
        limit = self.env.cr.now() - CODE_LIFETIME
        self.search([("create_date", "<=", limit)]).unlink()
