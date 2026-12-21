# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
# Client approval policies for the OAuth authorization server.
{
    "name": "OAuth Authorization Server Policy",
    "summary": "Control the approval of self-registered OAuth clients",
    "version": "17.0.1.0.0",
    "category": "Tools",
    "license": "AGPL-3",
    "author": "Dixmit, Quintagroup Software, Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/server-auth",
    "development_status": "Alpha",
    "depends": ["auth_oauth_server", "mail"],
    "data": [
        "data/oauth_policy_data.xml",
        "views/oauth_server_client_views.xml",
        "views/res_config_settings_views.xml",
        "views/oauth_policy_templates.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
}
