The app calls `POST /auth_oauth_google_app/signin` (JSON-RPC) with `id_token` (the
Google ID token). The answer is the session info, like `/web/session/authenticate`,
and the session cookie is set.

- If the account is an internal user, the answer is the error
  `….PasswordRequired`: ask for the password and call the route again with
  `id_token` and `password`.
- If a second factor is needed, the answer is `{"uid": null}`: the user signs in on
  the website instead.
