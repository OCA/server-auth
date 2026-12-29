# Copyright 2026 Moduon Team S.L.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)
{
    "name": "API Key Restrict Group",
    "summary": "Only the users of a group can generate API keys",
    "version": "20.0.1.0.0",
    "development_status": "Beta",
    "category": "Tools",
    "website": "https://github.com/OCA/server-auth",
    "author": "Moduon, Odoo Community Association (OCA)",
    "maintainers": ["chienandalu", "rafaelbn"],
    "license": "AGPL-3",
    "depends": ["base"],
    "data": [
        "security/res_groups.xml",
        "views/res_users_apikeys_views.xml",
        "views/res_users_views.xml",
    ],
}
