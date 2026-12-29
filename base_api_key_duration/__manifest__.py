{
    "name": "API Key Duration",
    "summary": "Allow custom and unlimited API key expiration",
    "version": "20.0.1.0.0",
    "category": "Technical",
    "author": "Therp BV, Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/server-auth",
    "license": "AGPL-3",
    "development_status": "Beta",
    "depends": ["base"],
    "data": [
        "views/res_groups_views.xml",
        "wizard/res_users_apikeys_description_views.xml",
    ],
    "installable": True,
}
