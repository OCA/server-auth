- There are no pages to log in again, give consent or choose an account. Requests with
  `prompt=login`, `prompt=consent`, `prompt=select_account` or `max_age` get the error
  `interaction_required`. The standard requires them, so the module can't be certified.
- The authorization address only accepts GET, and using a code twice is refused but
  doesn't cancel the tokens given the first time. The standard asks for both.
- Apps can't be restricted to some users or groups.
- There are no refresh tokens.
- Logging out of Odoo doesn't log the user out of the apps.
- Public clients (apps without a secret, such as command line tools) aren't supported.
- ID tokens last one hour and can't be revoked. After archiving a user, an app may let
  them in until the token expires, or for longer if it has its own session.
