Passwordless login with a code sent by email, off until an administrator
turns it on.

- The login page offers *Email me a login code*: the user enters their email
  or login and receives a login code by email.
- Login codes are digits, expire after a few minutes (5 by default) and work
  once. Asking for a new code cancels the previous one.
- Too many wrong tries cancel the code, and the user is emailed that it was
  cancelled and from which IP address.
- Code requests and wrong codes are limited per user and per IP address.
- The page answers the same for known and unknown emails.
- Codes already sent stop working when the user's email, login or password
  changes, or when the user is archived.
- Optionally, internal users can no longer log in with a password.
- Identity checks for sensitive actions, such as creating an API key, accept
  a login code for users without two-factor authentication or without
  password login.
- Signup and password reset are unchanged.
