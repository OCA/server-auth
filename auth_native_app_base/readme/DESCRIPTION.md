Technical base of the native app authentication modules. On its own it adds no way
to sign up or sign in; install one of:

- `auth_signup_app_attest_ios`: signup from an iOS app, secured with Apple App Attest;
- `auth_signup_app_attest_android`: signup from an Android app, secured with Android
  Key Attestation;
- `auth_oauth_google_app`: sign in from an app with a Google ID token;
- `auth_signin_apple`: Sign in with Apple, on the website and from an iOS app.

What they share:

- `POST /auth_native_app_base/signup/challenge`: a one-time challenge for attested signups,
  a timestamp and random value signed by this server (HMAC with `database.secret`),
  valid for 15 minutes. Nothing is stored. The app attests
  `SHA-256("<challenge>\n<login>\n<name>")`, so an attestation is bound to the
  challenge and to the account it signs up.
- Attested keys (`auth.app.attest.key`, Settings > Users & Companies > App Signups):
  each key can sign up one account only.
- Account creation like the website's signup (signup must be open, valid and unique
  email, template user), always as a portal user, marked with the app it signed up in
  (`res.users.app_signup_platform`, a filter and group-by of the users list).
- The answer of a signup or sign-in: a session like `/web/session/authenticate`.
- A per-IP rate limit of the public routes (per server process).

Developers can change how accounts are created and what the app gets back by
overriding `NativeAppController._app_signup_create_user` and
`_app_signup_response`, e.g. to require an email confirmation code before the first
sign-in.
