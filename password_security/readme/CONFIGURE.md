Navigate to General Settings under Configuration Scroll down to the
`Password Policy` section Set the policies to your liking.

Password complexity requirements will be enforced upon next password
change for any user in that company.

**Settings & Defaults**

These are defined at the company level:

[TABLE]

**Rejecting guessable passwords**

Two more settings in the `Password Policy` section reject passwords that
satisfy the complexity rules but are among the first guesses of any
targeted attack. Both are opt-in: they are OFF by default, on new
installs and on upgrades alike.

- *Reject common passwords*: rejects a short built-in list of obvious
  defaults (`admin`, `odoo`, `P@ssw0rd`, `motdepasse`, `matkhau`, ...)
  and their variants: case, a year or a few symbols before or after,
  leetspeak (`Admin2026!`, `Passw0rd!`), or two entries joined together
  (`odooadmin`).
- *Reject passwords containing user or company information*: rejects
  passwords based on the user's login, email, name, phone number or
  company names, or on the database name (`Acme2026!`, `jdoe2024`,
  `iloveacmecorp`).

The built-in list is deliberately small and generic; it is not a breach
corpus, and passing these checks does not make a password strong. Each
project's own defaults (seed data, demo users, sample environment files)
are the likeliest guesses on its instances: add them, one per line, in
*Additional common passwords*, shown when the first setting is enabled.
They are rejected with their variants like the built-in entries. Entries
shorter than `password_security.min_token_length` (4 characters by
default, see below) are ignored.

Note that the additional entries are stored in plain text in a system
parameter (`password_security.common_extra`), readable by system
administrators.

For long lists, override `res.users._get_password_common_list()` in
another module instead.

How strict the matching is can be tuned with system parameters
(*Settings > Technical > Parameters > System Parameters*); a missing
parameter, or one that is not a whole number, means the default value:

- `password_security.max_extra_letters` (default `2`): how many letters
  may be typed before or after an entry or user data while the password
  is still a variant of it. Digits, symbols and leetspeak letters are
  not counted.
- `password_security.min_token_length` (default `4`): entries and user
  data shorter than this are ignored.
- `password_security.min_login_token_length` (default `3`): the login
  and the local part of the email use this minimum instead, so that a
  short login (`bob`) is still rejected in `Bob2026!x`.
- `password_security.min_substring_length` (default `5`): a full company
  name at least this long is rejected anywhere in the password
  (`iloveacmecorp`).

Short entries also reject some real words. With the defaults, the
built-in `demo`, `portal` and `test` entries (the passwords of Odoo's
demo users and a classic default) reject `Demons2026!`, `Portals2026!`,
`Tests2026!` or `Latest!`, while `Contest2026!` or `Demolish2026!`
(more than 2 extra letters) are accepted. Lower
`password_security.max_extra_letters` to relax this, or raise it to be
stricter.

Like the other rules, these checks only apply when a password is set or
changed; existing passwords are not invalidated.
