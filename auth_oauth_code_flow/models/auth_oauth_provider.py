# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AuthOauthProvider(models.Model):
    _inherit = "auth.oauth.provider"

    # Every field of this addon is prefixed/named uniquely on purpose: this
    # addon must never redeclare a field owned by another addon (``flow``,
    # ``token_endpoint``, ``client_secret``, ``token_map`` belong to
    # ``auth_oidc``), otherwise installing both would make one silently
    # override the attributes of the other.
    use_code_flow = fields.Boolean(
        string="OAuth2 Authorization Code Flow",
        help="Sign in with the OAuth2 authorization code flow (no OpenID "
        "Connect, no ID token), e.g. for GitHub. Do not enable it on an "
        "OpenID Connect provider.",
    )
    code_flow_token_endpoint = fields.Char(
        string="Code Flow Token URL",
        help="Endpoint where the authorization code is exchanged for an "
        "access token.",
    )
    code_flow_client_secret = fields.Char(
        help="Client secret of the OAuth application at the provider.",
    )
    code_flow_token_map = fields.Char(
        help="Some providers do not name the keys of their user information "
        "response as Odoo expects. List 'from:to' pairs separated by spaces, "
        "e.g. 'uid:user_id handle:login'.",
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

    @api.constrains("use_code_flow")
    def _check_code_flow_not_openid_connect(self):
        # ``flow`` only exists when auth_oidc is installed; look it up
        # dynamically so this addon does not depend on it.
        if "flow" not in self._fields:
            return
        for provider in self:
            if provider.use_code_flow and provider.flow in (
                "id_token",
                "id_token_code",
            ):
                raise ValidationError(
                    self.env._(
                        "Provider %s is an OpenID Connect provider: disable "
                        "the OAuth2 Authorization Code Flow on it.",
                        provider.name,
                    )
                )

    def _code_flow_map_token_values(self, values):
        """Apply ``code_flow_token_map`` ('from:to' pairs) to ``values``.

        Raises ValueError on a malformed map. Existing keys are never
        overwritten.
        """
        self.ensure_one()
        values = dict(values)
        for pair in (self.code_flow_token_map or "").split():
            from_key, sep, to_key = (k.strip() for k in pair.partition(":"))
            if not sep or not from_key or not to_key:
                raise ValueError(pair)
            if to_key not in values:
                values[to_key] = values.get(from_key, "")
        return values
