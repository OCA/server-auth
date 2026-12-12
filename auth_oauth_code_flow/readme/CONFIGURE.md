Create or edit an OAuth provider (Settings > Users & Companies > OAuth
Providers) and tick **OAuth2 Authorization Code Flow**.

| Field | Meaning |
|---|---|
| Client ID / Client Secret | From your OAuth application at the provider. |
| Authorization URL | Provider's authorization endpoint. |
| Token URL | Endpoint where the code is exchanged for a token. |
| Token Map | Optional ``from:to`` pairs applied to the userinfo response. |
| Userinfo URL | Returns the profile as JSON; must contain an ``id``, ``sub`` or ``user_id`` (or map one with the Token Map, e.g. ``uid:user_id``). |
| Scope | Scopes to request. |
| Token endpoint authentication | *HTTP Basic*, *Client ID and secret in request body* or *None*. Use what your provider documents. |
| Use PKCE | Send a per-attempt S256 PKCE challenge. Disable only for a provider that does not support PKCE. |
| Email URL | Optional. See below. |

The redirect URI to register at the provider is
``<your Odoo URL>/auth_oauth/signin``.

The *Userinfo URL* is the only identity source of this flow. The *Data
URL* of Odoo core providers is not used.

## Email lookup

Some providers omit the email from the profile when it is private. If
*Email URL* is set and the profile has no email, Odoo calls it with the
same access token and expects a JSON list of objects with ``email``,
``primary`` and ``verified``. The primary address is used if it is
verified; otherwise another verified address is used; unverified
addresses are never used. Private addresses are fine. If the request
fails or nothing suitable is returned, the login continues without an
email.

When no email is available, the provider's ``login`` value (e.g. the
GitHub username) is used as the Odoo login for newly created users and
the email field is left empty. Odoo's sign-up normally copies the login
into the email field; for this flow the module reverts that, in
``signup()``, only for users created by an OAuth2 (Authorization Code
Flow) provider. When the user was invited and the invitation partner
already has an email, that address is kept. Other providers keep Odoo's
default behavior.

## GitHub

A disabled **GitHub** provider is installed. Set the Client ID and
Client Secret of your GitHub OAuth App, then enable it. It is configured
with:

- Scope ``read:user user:email`` (``user:email`` is needed to read
  private email addresses; users do not have to make their email public)
- Userinfo URL ``https://api.github.com/user``
- Email URL ``https://api.github.com/user/emails``
- Token endpoint authentication: *Client ID and secret in request body*

PKCE is enabled by default. GitHub supports it for OAuth Apps and GitHub
Apps (``code_challenge``, ``code_challenge_method=S256``,
``code_verifier``), see the [GitHub changelog of
2025-07-14](https://github.blog/changelog/2025-07-14-pkce-support-for-oauth-and-github-app-authentication/).
