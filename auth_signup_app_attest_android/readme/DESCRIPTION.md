Account signup for a native Android app, without a browser and without a captcha: the
Android counterpart of `auth_signup_app_attest_ios` (iOS, Apple App Attest).

The website's signup form can be protected by a captcha, which a native app can't
solve. Instead the app proves with
[Android Key Attestation](https://developer.android.com/privacy-and-security/security-key-attestation)
that the request comes from a genuine build of the app (its package name and signing
certificate) on a device with secure hardware and a locked, verified system. No Google
account, Play Console or Google Cloud project is needed: the proof is a certificate
chain checked offline against Google's attestation roots.

1. The app asks `POST /auth_signup_app_attest_android/challenge` for a challenge (the
   signed, 15-minute challenge of `auth_native_app_base`). The route fails while the
   Android signup is not set up, so the app can offer the website right away.
2. It creates a key in the Android Keystore with
   `SHA-256("<challenge>\n<login>\n<name>")` as attestation challenge and reads the
   key's certificate chain.
3. It sends the challenge, the chain (DER, base64, leaf first) and name, email and
   password to `POST /auth_signup_app_attest_android/signup`. The server checks
   - the chain's signatures, up to one of Google's hardware attestation roots
     (`data/google_hardware_attestation_roots.pem`), and the CA certificates' dates;
   - Google's revocation list (downloaded once a day; if Google can't be reached the
     last list is used, or none);
   - the challenge;
   - that the key lives in a TEE or StrongBox, not in software;
   - the root of trust: locked bootloader and verified boot (configurable);
   - package name and signing certificate of the app that created the key;
   - that the key has not signed up an account before (Settings > Users & Companies >
     App Signups),

   then creates the account like the website's signup (portal user, marked "Android
   app") and signs it in.

The module also adds the app to `/.well-known/assetlinks.json` (served by
`auth_passkey` for Odoo's own apps, which stay), so links of this site open the app
(Android App Links).
