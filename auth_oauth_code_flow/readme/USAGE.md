- Enable the provider; a button appears on the Odoo login page.
- On first login, a user is created (subject to the database's sign-up
  settings) and bound to the provider account through its user id. Later
  logins match on that id, not on email or login.
- A newly created user whose login (for example a GitHub username)
  already belongs to another Odoo user is denied.
- Combined with ``auth_oauth_multi_token``: users already linked to the
  provider account can log in, and each login is recorded as an additional
  token. That addon only signs in OAuth identities that already exist, for
  every provider, so a first-time login through this flow is refused
  while it is installed.
