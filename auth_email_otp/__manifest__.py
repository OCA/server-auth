# Copyright 2026 Ra Mänd
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Email OTP Login",
    "summary": "Passwordless login with a one-time code sent by email",
    "version": "20.0.1.0.0",
    "category": "Tools",
    "website": "https://github.com/OCA/server-auth",
    "author": "Ra Mänd, Odoo Community Association (OCA)",
    "maintainers": ["ram4nd"],
    "development_status": "Beta",
    "license": "AGPL-3",
    "installable": True,
    "depends": ["base_setup", "mail"],
    "data": [
        "security/res_groups.xml",
        "security/ir.access.csv",
        "data/ir_cron_data.xml",
        "data/mail_template_data.xml",
        "views/auth_email_otp_log_views.xml",
        "views/login_templates.xml",
        "views/res_config_settings_views.xml",
        "wizards/res_users_identitycheck_views.xml",
    ],
    "uninstall_hook": "uninstall_hook",
    "assets": {
        "web.assets_backend": [
            "auth_email_otp/static/src/check_identity/*",
        ],
        "web.assets_frontend": [
            "auth_email_otp/static/src/check_identity/*",
        ],
        "web.assets_unit_tests": [
            "auth_email_otp/static/tests/**/*",
        ],
    },
}
