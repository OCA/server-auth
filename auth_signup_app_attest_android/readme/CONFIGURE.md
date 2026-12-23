Signup must be open ("Free sign up"), see `auth_native_app_base`.

System parameters (Settings > Technical > System Parameters):

- `auth_signup_app_attest_android.package_name`: the app's `applicationId`, e.g.
  `com.example.app`.
- `auth_signup_app_attest_android.signature_digests`: SHA-256 fingerprints of the
  certificates the app is signed with, comma separated (`AB:CD:…` or plain hex).
  Without package name and fingerprints the Android signup is off (the app can then
  offer the website) and `assetlinks.json` does not list the app. Get them with
  `./gradlew signingReport` or `keytool -list -v -keystore <keystore>`; with Play App
  Signing use the app signing key from the Play Console (and the upload or debug key
  for builds installed from Android Studio, if those should be able to sign up).
- `auth_signup_app_attest_android.require_verified_boot`: reject devices with an
  unlocked bootloader or an unverified system (default `True`).
- `auth_signup_app_attest_android.allow_emulator`: for testing only, also accept the
  emulator's software attestation: chains that don't end in a Google root, keys that
  aren't hardware-backed and unverified boot (default `False`). Such a signup can be
  forged by any script, so turn it off again after testing.

Emulators and devices without hardware key attestation can't sign up in the app,
unless `allow_emulator` is on.
