# Copyright 2026 Vortex Dimensión Digital
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

{
    "name": "OpenID Connect Server",
    "summary": "Let internal users log in to other apps with their Odoo account",
    "version": "19.0.1.0.0",
    "development_status": "Alpha",
    "category": "Tools",
    "license": "LGPL-3",
    "author": "Vortex Dimensión Digital, Odoo Community Association (OCA)",
    "maintainers": ["arch-fan"],
    "website": "https://github.com/OCA/server-auth",
    "depends": ["web"],
    "data": [
        "security/ir.model.access.csv",
        "views/oidc_server_client_views.xml",
    ],
}
