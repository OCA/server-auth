# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

from odoo import fields, models


class AuthOauthProvider(models.Model):
    _inherit = "auth.oauth.provider"

    flow = fields.Selection(
        selection_add=[("access_token_code", "OAuth2 (Authorization Code Flow)")],
        ondelete={"access_token_code": "set default"},
    )
    token_endpoint_auth_method = fields.Selection(
        [
            ("client_secret_basic", "HTTP Basic authentication"),
            ("client_secret_post", "Client ID and secret in request body"),
            ("none", "None (public client)"),
        ],
        default="client_secret_basic",
        required=True,
        help="How Odoo authenticates to the token endpoint. "
        "Only used by the OAuth2 (Authorization Code Flow).",
    )
    use_pkce = fields.Boolean(
        string="Use PKCE",
        default=True,
        help="Send an S256 PKCE challenge with a verifier generated for each "
        "login attempt. Disable only for a provider that does not support PKCE. "
        "Only used by the OAuth2 (Authorization Code Flow).",
    )
    email_endpoint = fields.Char(
        string="Email URL",
        help="Optional. Called with the access token when the user info "
        "response has no email. It must return a list of objects with "
        "'email', 'primary' and 'verified' keys (GitHub format). The primary "
        "verified address is used. "
        "Only used by the OAuth2 (Authorization Code Flow).",
    )
