# Copyright 2026 Vortex Dimensión Digital
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import consteq, single_email_re

PRIVATE_KEY_PARAMETER = "auth_oidc_server.private_key"
TOKEN_LIFETIME = 3600  # seconds


def b64url(data):
    """Encode bytes as tokens, keys and PKCE need: URL-safe base64, no padding."""
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def sha256_hex(text):
    """Hash a secret or a code, so that only its hash is stored."""
    return hashlib.sha256(text.encode()).hexdigest()


class OidcServerClient(models.Model):
    _name = "oidc.server.client"
    _description = "OpenID Connect Client"
    _rec_name = "identifier"
    _order = "identifier"

    identifier = fields.Char(string="Client ID", required=True)
    client_secret_hash = fields.Char(copy=False)
    redirect_uris = fields.Text(
        string="Redirect URIs",
        required=True,
        help="Addresses where users can be sent after logging in, one per line.",
    )

    _identifier_unique = models.Constraint(
        "unique(identifier)", "The Client ID must be unique."
    )

    @api.constrains("redirect_uris")
    def _check_redirect_uris(self):
        for client in self:
            for uri in client.redirect_uris.split():
                parts = urlsplit(uri)
                local = parts.hostname in ("localhost", "127.0.0.1", "::1")
                # Codes must not travel unencrypted (RFC 9700 §2.6)
                unencrypted = parts.scheme == "http" and not local
                if not parts.scheme or unencrypted or "#" in uri:
                    raise ValidationError(self.env._("Invalid redirect URI: %s", uri))

    def action_generate_secret(self):
        """Replace the secret and show the new one, which can't be read again."""
        self.ensure_one()
        secret = secrets.token_urlsafe(32)
        # No sudo: any user can call this method, and only access rights stop them
        self.client_secret_hash = sha256_hex(secret)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Copy this secret now, it won't be shown again"),
                "message": secret,
                "sticky": True,
            },
        }

    def _check_secret(self, secret):
        # Without a stored hash (new or unknown app), no secret is correct
        return consteq(self.client_secret_hash or "", sha256_hex(secret))

    @api.model
    def _is_user_allowed(self, user):
        return user.active and user._is_internal()

    @api.model
    def _get_claims(self, user):
        claims = {"sub": f"odoo-{user.id}", "name": user.name}
        # Never the email field: users can edit it, and apps match accounts by email
        email = user.login.lower()
        if single_email_re.fullmatch(email):
            claims["email"] = email
        return claims

    @api.model
    def _get_issuer(self):
        return self.get_base_url().rstrip("/")

    @api.model
    def _get_private_key(self):
        """Return the key that signs the ID tokens. The first call creates it."""
        parameters = self.env["ir.config_parameter"].sudo()
        # Not get_param: its cache can keep using a key that was deleted
        pem = parameters.search([("key", "=", PRIVATE_KEY_PARAMETER)]).value
        if pem:
            return serialization.load_pem_private_key(pem.encode(), password=None)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        parameters.set_param(PRIVATE_KEY_PARAMETER, pem.decode())
        return key

    @api.model
    def _get_public_jwk(self, private_key):
        """Return the public part of the key in the format apps read (RFC 7517)."""
        numbers = private_key.public_key().public_numbers()
        # Only these members, in this order: their hash is the key id (RFC 7638 §3)
        jwk = {
            "e": b64url(numbers.e.to_bytes(3, "big")),
            "kty": "RSA",
            "n": b64url(numbers.n.to_bytes(256, "big")),
        }
        content = json.dumps(jwk, separators=(",", ":"))
        key_id = b64url(hashlib.sha256(content.encode()).digest())
        return {**jwk, "use": "sig", "alg": "RS256", "kid": key_id}

    def _get_id_token(self, user, nonce):
        now = int(time.time())
        claims = {
            "iss": self._get_issuer(),
            "aud": self.identifier,
            "iat": now,
            "exp": now + TOKEN_LIFETIME,
            **self._get_claims(user),
        }
        if nonce:
            claims["nonce"] = nonce
        private_key = self._get_private_key()
        key_id = self._get_public_jwk(private_key)["kid"]
        header = {"alg": "RS256", "typ": "JWT", "kid": key_id}
        content = ".".join(b64url(json.dumps(x).encode()) for x in (header, claims))
        signature = private_key.sign(
            content.encode(), padding.PKCS1v15(), hashes.SHA256()
        )
        return f"{content}.{b64url(signature)}"
