Turn email codes on in *Settings > General Settings > Integrations > Email
OTP login*. They are off by default.

Outgoing mail must work. The scheduled action *Email OTP Login: send login
codes* sends the codes, so it needs a free cron worker within the code
validity, or codes arrive late.

Settings:

- **Code validity (minutes)**: how long a code works (default 5).
- **Code length**: digits in a code, 6 to 10 (default 6).
- **Wrong tries per code**: wrong codes that cancel a code (default 3).
- **Codes per user and IP**: codes sent to a user per window for one IP
  address (default 5).
- **Codes per user from all IPs**: codes sent to a user per window (default
  20).
- **Code requests per IP**: requests from one IP address per window (default
  20).
- **Wrong codes per IP**: wrong codes from one IP address per window
  (default 20). An IP address at this limit cannot request codes either.
- **Wrong codes per user**: wrong codes for one user per window, from any IP
  address (default 10). Each other IP address counts for at most *Wrong
  tries per code* (and always below this limit), so that one address cannot
  lock a user out.

The two limits per user from all IPs do not block an IP address the user
had a session from in the last 30 days: other addresses cannot lock a user
out where they usually log in. The limits per IP still apply there.
- **Limit window (minutes)**: how long the limits count (default 15).
- **No password login for internal users**: see below (default off).

Turning *Email OTP login* off also turns *No password login for internal
users* off. The send job drops the waiting code requests the next time it
runs.

*No password login for internal users* applies to internal users with an
email address who are not in the group *Keep password login*. Portal users
and users without an email address keep their password. Whoever turns the
option on is added to *Keep password login*; add other administrators and
service accounts too. RPC accepts only API keys from affected users.
Affected users cannot change or remove their own email address: an
administrator does it for them.

If codes are not being sent (the scheduled action is stopped or deleted, or
it has not run since a request that waits longer than a code is valid), the
code page tells users to log in with their password, password login comes
back for affected users until codes are sent again (RPC still takes only
API keys), the settings page says so, and the log warns once an hour per
worker process. A send job busy with many requests still counts as running.
When a user's code cannot be sent until it expires (the mail server refuses
it, or sending fails), that user alone gets password login back for an
hour.

The old address is told of every change of a user's email address. When a
user changes their own address, or a non-administrator changes it, no login
codes are sent to that user for 24 hours. *Settings > Technical > Security > Login Code Attempts* (developer
mode) lists code requests, wrong codes and email changes: delete entries to
lift a limit or the wait.

Two-factor authentication still applies after a login code. Users whose
second factor is an email code (`auth_totp_mail`) get no login code unless
password login is off for them; then the login code is their only factor,
as a second code would go to the same mailbox.

With 6-digit codes and the default limits, guessing a user's code is slow
but possible over days: use longer codes on exposed sites. Install a captcha
module (such as `google_recaptcha`) on public sites. Behind a reverse proxy,
run Odoo with `--proxy-mode`, and have the proxy set both
`X-Forwarded-For` and `X-Forwarded-Host`: Odoo ignores the client address
without the latter, and the per-IP limits would then count every user as
the proxy. IPv6 addresses are limited per /64 network.

If mail breaks while password login is off, turn password login back on in
`odoo shell`:
`env["ir.config_parameter"].set_bool("auth_email_otp.disable_password", False)`
then `env.cr.commit()`.

*Login Code Attempts* keeps IP addresses and browser names for at least 24
hours, and a typed login only until its request is handled.

Neutralizing a database turns email codes and *No password login for
internal users* off. Uninstalling the module removes its settings; users
who never set a password then need a password reset.
