**Website**: once the Services ID is set, the login and signup pages show "Sign in
with Apple".

**App**: the app makes a random nonce, asks Apple for a sign-in with
`ASAuthorizationAppleIDRequest` and the nonce's SHA-256 (hex), then calls
`POST /auth_signin_apple/app/signin` (JSON-RPC) with `identity_token`, `nonce` (the
random nonce itself), `authorization_code` and, at the first sign-in, `given_name` and
`family_name` (Apple sends the name only once). The answer is the session info, like
`/web/session/authenticate`, and the session cookie is set; `{"uid": null}` if a
second factor is needed (the user then signs in on the website).
