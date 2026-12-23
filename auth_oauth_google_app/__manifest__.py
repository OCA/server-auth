# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Google Sign-In for Native Apps",
    "summary": "Sign in to Odoo from a native app with a Google ID token, "
    "linked like the website's Sign in with Google",
    "version": "20.0.1.0.0",
    "category": "Hidden/Tools",
    "website": "https://github.com/OCA/server-auth",
    "author": "mytime.click, Odoo Community Association (OCA)",
    "development_status": "Alpha",
    "maintainers": ["weinni2000"],
    "license": "AGPL-3",
    "installable": True,
    "depends": ["auth_native_app_base", "auth_oauth"],
    "external_dependencies": {"python": ["cryptography", "requests"]},
}
