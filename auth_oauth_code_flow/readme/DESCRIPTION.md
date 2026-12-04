This module adds an **OAuth2 (Authorization Code Flow)** option to OAuth
providers, for providers that do not implement OpenID Connect and
therefore return no ID token (for example GitHub).

This module depends on ``auth_oauth`` and ``auth_oidc``, and on nothing
else. ``auth_oidc`` owns the provider's *Auth Flow* selection and the
*Client Secret*, *Token URL* and *Token Map* fields, which this module
extends rather than redeclares: declaring a second ``flow`` field would
replace the OpenID Connect options of ``auth_oidc``. It does not depend on
``auth_oauth_multi_token`` or any other optional authentication addon.

How it relates to ``auth_oidc``:

- **OAuth2 (Authorization Code Flow)** (this module, ``access_token_code``):
  Odoo exchanges the authorization code for an access token on the
  server, reads the user's profile from the *Userinfo URL* and signs the
  user in through the standard Odoo OAuth sign-up/sign-in process. No ID
  token is validated. If the provider returns one anyway, it is ignored.
- **OpenID Connect (authorization code flow)** (``auth_oidc``,
  ``id_token_code``): unchanged. Use it for OpenID Connect providers
  such as Keycloak or Azure AD; it validates the ID token.

What the new flow does, and what it does not do:

- The login link uses ``response_type=code``, so the access token is
  never exposed in the browser URL.
- Each login attempt gets its own ``state`` nonce, stored in the
  server-side session of the browser that started it. The callback is
  rejected if the nonce is unknown, already used, or issued for another
  provider.
- Optionally (enabled by default), each attempt also gets its own PKCE
  S256 verifier, kept in the same server-side session and sent with the
  token request. The provider-level ``code_verifier`` field of
  ``auth_oidc`` is not used by this flow.
- The token endpoint client authentication method is configurable per
  provider (HTTP Basic, secret in the request body, or none).
- The access token is sent to the user information endpoint in an
  ``Authorization: Bearer`` header. This is only done for providers using
  this flow; the global ``auth_oauth.authorization_header`` system
  parameter is not modified and other providers keep their behavior.
- If the profile has no email, an optional *Email URL* can be queried to
  find the primary verified address.

The flow requires the user's browser to send the same Odoo session cookie
to the callback as it used on the login page.
