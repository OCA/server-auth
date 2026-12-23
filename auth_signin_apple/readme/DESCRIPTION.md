Sign in with Apple, on the website's login and signup pages and from a native iOS app.
Apple requires it of an iOS app that offers another third-party sign-in such as Google
(App Store Review Guideline 4.8). No Apple library is needed.

- **App**: the app signs in with Apple's native sheet (AuthenticationServices) and sends
  the identity token, its nonce and the authorization code to
  `POST /auth_signin_apple/app/signin`. The server checks the token against Apple's
  published keys: signature, issuer, audience (the app's bundle id), expiry and nonce,
  then starts a session like `/web/session/authenticate`.
- **Website**: "Sign in with Apple" next to the other login options goes to Apple
  (`/auth_signin_apple/authorize`), which posts the result back to
  `/auth_signin_apple/signin` (`response_mode=form_post`). That cross-site POST comes
  without the session cookie, so the sign-in's state travels in a cookie of its own
  (`SameSite=None`), and the nonce is derived from it.

The account: the one linked to the Apple ID (`res.users.apple_uid`), else the portal
account with the email address Apple confirmed (now linked), else a new portal account
(if signup is open; through `auth_native_app_base`, marked "iOS app" when created from
the app). Internal users are never linked automatically: they keep signing
in with their password. The module has its own fields rather than auth_oauth's single
provider link, so the same person can also sign in with Google.

**Account deletion** revokes the Apple sign-in at Apple, as App Store Review Guideline
5.1.1(v) requires: the first sign-in's authorization code is exchanged for a refresh
token, which is revoked when the portal user deletes the account.
