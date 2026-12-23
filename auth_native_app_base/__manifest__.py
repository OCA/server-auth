# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Native App Authentication Base",
    "summary": "Shared base for account signup and sign-in from native mobile apps",
    "version": "20.0.1.0.0",
    "category": "Hidden/Tools",
    "website": "https://github.com/OCA/server-auth",
    "author": "mytime.click, Odoo Community Association (OCA)",
    "development_status": "Alpha",
    "maintainers": ["weinni2000"],
    "license": "AGPL-3",
    "installable": True,
    "depends": ["auth_signup"],
    "data": [
        "security/ir.access.csv",
        "views/auth_app_attest_key_views.xml",
        "views/res_users_views.xml",
    ],
}
