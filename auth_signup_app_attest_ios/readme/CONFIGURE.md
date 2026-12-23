- Signup must be open, see `auth_native_app_base`.
- System parameters (Settings > Technical > System Parameters):
  - `auth_signup_app_attest_ios.app_id`: `<Apple team id>.<bundle id>` of the app, e.g.
    `ABCDE12345.com.example.app`. Attestations of other apps are rejected. Empty: the
    signup is off.
  - `auth_signup_app_attest_ios.allow_development`: `True` to also accept builds installed
    from Xcode (App Attest development environment). They are signed by the same
    team, so others can't produce them. Default: only App Store and TestFlight builds.
  - `auth_signup_app_attest_ios.app_link_paths`: comma separated paths of this site that
    open the app (universal links), e.g. `/web/reset_password`. Served at
    `/.well-known/apple-app-site-association` once the app id is set; the app needs
    the Associated Domains entitlement `applinks:<your domain>`. A reverse proxy must
    pass that path to Odoo unchanged (no redirect): Apple fetches it when the app is
    installed.

The Apple App Attestation Root CA is bundled in `data/` (valid until 2045).
