This module turns Odoo into an OpenID Connect provider, so the internal users of
a company can log in to other apps with their Odoo account. It is the opposite of
`auth_oidc`, which lets users log in to Odoo with an account from somewhere else.

Every active internal user can log in to every registered app. Portal users can't.

Apps receive this about the user:

- `sub`: `odoo-<id>`, where `<id>` is the database id of the user.
- `name`: the name of the user.
- `email`: the login in lower case, only if it is an email address. The email field
  is not used because users can edit their own, and many apps match accounts by
  email. Typing a colleague's address would be enough to get into their account.
