This module adds an **OAuth2 (Authorization Code Flow)** option to OAuth
providers, for providers that do not implement OpenID Connect and
therefore return no ID token (for example GitHub).

This module depends on ``auth_oauth`` only. It is fully independent from
``auth_oidc``: it declares its own fields (``use_code_flow``,
*Token URL*, *Client Secret*, *Token Map*) instead of reusing or
redeclaring ``flow``, ``token_endpoint``, ``client_secret`` or
``token_map`` of ``auth_oidc``, and it needs neither ``python-jose`` nor
any JWT code. It can be installed with or without ``auth_oidc``; both
can be used side by side on different providers.

How it relates to ``auth_oidc`` when both are installed:

- **OAuth2 (Authorization Code Flow)** (this module, *OAuth2
  Authorization Code Flow* checkbox on the provider): Odoo exchanges the
  authorization code for an access token on the server, reads the user's
  profile from the *Userinfo URL* and signs the user in through the
  standard Odoo OAuth sign-up/sign-in process. No ID token is validated.
  If the provider returns one anyway, it is ignored.
- **OpenID Connect** (``auth_oidc``, ``flow`` field): unchanged. Use it
  for OpenID Connect providers such as Keycloak or Azure AD. A provider
  must use one or the other: enabling the checkbox on an OpenID Connect
  provider is refused.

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
  ``auth_oidc`` (if installed) is not used by this flow.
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
