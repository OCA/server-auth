# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Sign in with Apple",
    "summary": "Sign in with Apple on the login page and from a native iOS app",
    "version": "20.0.1.0.0",
    "category": "Hidden/Tools",
    "website": "https://github.com/OCA/server-auth",
    "author": "mytime.click, Odoo Community Association (OCA)",
    "development_status": "Alpha",
    "maintainers": ["weinni2000"],
    "license": "AGPL-3",
    "installable": True,
    # auth_oauth: the one-time token credential that starts the session, and the
    # login page's list of sign-in buttons.
    "depends": ["auth_native_app_base", "auth_oauth"],
    "external_dependencies": {"python": ["cryptography", "requests"]},
    "data": ["views/login_templates.xml"],
}
