Account signup for a native iOS app, without a browser and without a captcha.

The website's signup form (`/web/signup`) can be protected by a captcha, which a native
app can't solve. This module adds a JSON-RPC signup for the app, protected instead by
[Apple App Attest](https://developer.apple.com/documentation/devicecheck/establishing-your-app-s-integrity):
the app proves that the request comes from a genuine, unmodified installation of the
app (signed by your Apple team) on a genuine Apple device.

1. The app asks `POST /auth_native_app_base/signup/challenge` for a challenge (see
   `auth_native_app_base`).
2. It creates an App Attest key and has Apple attest it, with
   `SHA-256("<challenge>\n<login>\n<name>")` as client data, so the attestation is
   bound to the challenge and to the account it signs up.
3. It sends the challenge, the key id, the attestation and the account data (name,
   email, password) to `POST /auth_signup_app_attest_ios/signup`. The server checks
   the challenge and the attestation (certificate chain up to the bundled Apple App
   Attestation Root CA, nonce, app id, new key, environment), then creates the account
   like the website's signup as a portal user, marked "iOS app", signs it in and
   returns the session info.

Each App Attest key can sign up one account only (Settings > Users & Companies > App
Signups).

The module can also serve `/.well-known/apple-app-site-association`, so links of this
site (e.g. in emails) open the app (universal links).
