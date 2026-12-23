The Android app signs up an account:

1. `POST /auth_signup_app_attest_android/challenge` (JSON-RPC, no parameters) returns
   `{"challenge": "…", "expires_in": 900}`.
2. The app creates a key in the Android Keystore with
   `KeyGenParameterSpec.Builder(…).setAttestationChallenge(clientData)`, where
   `clientData` is `SHA-256("<challenge>\n<login>\n<name>")` (UTF-8), and reads
   `KeyStore.getCertificateChain(alias)`.
3. `POST /auth_signup_app_attest_android/signup` with `challenge`,
   `certificate_chain` (list of base64 DER certificates, leaf first), `name`, `login`
   (the email address) and `password`. The answer is the session info of the new,
   signed-in account; the session cookie is set.

The users list can be filtered and grouped by the app an account signed up in.
