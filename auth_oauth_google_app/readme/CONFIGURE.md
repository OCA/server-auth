- System parameter `auth_oauth_google_app.client_ids` (Settings > Technical > System
  Parameters): the OAuth client ids of your Google Cloud project whose ID tokens are
  accepted (the token's `aud`), comma separated, e.g. the iOS client, the Android
  client, and the Web client (the audience of tokens from Google's SDKs when the app
  sets a server client id). Empty: Google sign-in in the app is off.
- New accounts need signup to be open, like the website's signup form ("Free sign
  up", `auth_signup.invitation_scope = b2c`).
- The website's own "Sign in with Google" is configured as usual in Settings >
  Integrations > OAuth Authentication > Google (module `auth_oauth`); the app and the
  website share the link between a Google account and an Odoo user.
