Sign in to Odoo from a native app (iOS, Android) with a Google account, without a
password and without a browser.

1. The app signs in at Google (Google Sign-In SDK, or OAuth 2.0 with PKCE in the
   system's sign-in sheet) and gets an ID token.
2. It sends the token to `POST /auth_oauth_google_app/signin`. The server checks it
   against Google's published keys: signature, issuer, audience (one of the configured
   client ids), expiry, and that Google confirmed the email address. No Google library
   is needed.
3. The server signs in the account linked to the Google account, the same link the
   website's "Sign in with Google" uses (module `auth_oauth`). Without one it links
   the portal account with that email address, or creates a new portal account (if
   signup is open). It then starts an Odoo session like `/web/session/authenticate`
   and returns the session info.

Internal users also need their password: without it the route answers
`PasswordRequired` (an `AccessDenied`), the app asks for the password and sends the
token again with it. Only then is the Google account linked; a second factor still has
to be given on the website. Google alone never opens an account with backend rights.

When a portal user deletes their account, its Google link is removed, so the same
Google account can sign up again.
