The iOS app signs up an account:

1. `POST /auth_native_app_base/signup/challenge` (JSON-RPC, no parameters) returns
   `{"challenge": "…", "expires_in": 900}`.
2. The app generates a key with `DCAppAttestService.generateKey()` and attests it with
   `attestKey(keyId, clientDataHash:)`, where `clientDataHash` is
   `SHA-256("<challenge>\n<login>\n<name>")` (UTF-8).
3. `POST /auth_signup_app_attest_ios/signup` with `challenge`, `key_id` (base64),
   `attestation` (base64), `name`, `login` (the email address) and `password`. The
   answer is the session info of the new, signed-in account; the session cookie is
   set.

Errors come as JSON-RPC errors: `UserError` (signup closed or not set up, email
already used, invalid email, challenge expired, too many attempts) with a message to
show, `AccessDenied` (attestation or challenge invalid, key already used).

Administrators see the attested keys and the accounts they created under Settings >
Users & Companies > App Signups.
