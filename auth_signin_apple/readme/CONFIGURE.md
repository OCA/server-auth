In your Apple Developer account:

1. The app's App ID: enable the capability **Sign in with Apple**.
2. For the website, a **Services ID** (e.g. `com.example.app.web`) with Sign in with
   Apple enabled for the app's primary App ID, your domain and the return URL
   `https://<your domain>/auth_signin_apple/signin`.
3. A **key** with Sign in with Apple enabled (for the same primary App ID): download
   the `.p8` file once and note its Key ID.

Then set the system parameters (Settings > Technical > System Parameters):

- `auth_signin_apple.app_client_ids`: the app's bundle id (the `aud` of the tokens the
  app sends), comma separated if there are several apps. Empty: sign-in from the app
  is off.
- `auth_signin_apple.services_id`: the Services ID. Empty: the website shows no Apple
  button.
- `auth_signin_apple.team_id`: your Apple Developer team id.
- `auth_signin_apple.key_id`: the key's Key ID.
- `auth_signin_apple.private_key`: the key, the `.p8` file's content (or only the
  lines between `BEGIN` and `END`, joined into one line). Without team, key id and key,
  signing in works, but deleting an account can't revoke the Apple sign-in. The key is
  a secret: consider setting it from the server environment (e.g. with
  `server_environment_ir_config_parameter`) rather than by hand.

New accounts need signup to be open, like the website's signup form ("Free sign up",
`auth_signup.invitation_scope = b2c`).
