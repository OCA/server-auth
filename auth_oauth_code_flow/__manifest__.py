# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

{
    "name": "Authentication OAuth2 Code Flow",
    "version": "20.0.1.0.0",
    "license": "AGPL-3",
    "author": ("KOBROS-TECH LTD, Odoo Community Association (OCA)"),
    "maintainers": ["kobros-tech"],
    "website": "https://github.com/OCA/server-auth",
    "summary": "OAuth2 Authorization Code flow for non-OIDC providers (e.g. GitHub)",
    "depends": ["auth_oauth", "auth_oidc"],
    "data": [
        "views/auth_oauth_provider.xml",
        "data/auth_oauth_data.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "auth_oauth_code_flow/static/src/scss/auth_oauth_code_flow.scss",
        ],
    },
}
