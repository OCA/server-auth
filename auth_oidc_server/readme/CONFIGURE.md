## Public address

Apps identify Odoo by the address in the system parameter `web.base.url`. Odoo
overwrites it every time an administrator logs in, with whatever address they used,
and some apps reject logins when it changes. Set it to the public address, for example
`https://odoo.example.com`, and create another parameter called `web.base.url.freeze`
with the value `True`.

If the server has several databases, set `dbfilter` so that each host name matches
only one. Apps call Odoo without a session, so the host name is the only way to know
which database they want.

## Registering an app

1. Go to *Settings \> Users & Companies \> OpenID Connect Clients* and add a line with
   a *Client ID* of your choice, such as `grafana`, and the *Redirect URIs* of the app,
   one per line. They must be exactly the ones the app sends. Plain `http` is only
   accepted for `localhost`.
2. Click *Generate Secret* and copy the secret to the app, together with the Client ID.
   It is shown only once. If you lose it, generate another one.

Many apps find the rest by themselves from the discovery address,
`https://odoo.example.com/.well-known/openid-configuration`. Others, such as Grafana
and Meet, ask for each address:

- Authorization: `https://odoo.example.com/oidc/authorize`
- Token: `https://odoo.example.com/oidc/token`
- User info: `https://odoo.example.com/oidc/userinfo`
- Keys (JWKS): `https://odoo.example.com/oidc/jwks`

## Who can act as another user

Apps trust what Odoo says, so whoever can act as another user in Odoo can also do it in
the apps. Besides the administrators, these are:

- Users with *Access Rights*, who can change the login of any user.
- Website designers and mail template editors. Their templates can read and change data
  without access checks.
- Users of addons such as `impersonate_login` or `auth_admin_passkey`.

Some apps match accounts by email. Before you give somebody a login that belonged to
another person, delete the old account in those apps.

## Signing key

ID tokens are signed with the key in the system parameter
`auth_oidc_server.private_key`, which Odoo creates the first time it is needed. Whoever
has it can sign tokens in the name of any user. To rotate it, delete the parameter. Odoo
creates another key and the apps pick it up. Their secrets don't change.

Neutralizing a copy of the database removes the key and the secrets of the apps. If you
keep a copy that isn't neutralized, delete the parameter in it, because it is the same
key as in production.
