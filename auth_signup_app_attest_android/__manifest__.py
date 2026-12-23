# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Signup from Native Apps (Android Key Attestation)",
    "summary": "Account signup for a native Android app, without a captcha, "
    "secured with Android Key Attestation",
    "version": "20.0.1.0.0",
    "category": "Hidden/Tools",
    "website": "https://github.com/OCA/server-auth",
    "author": "mytime.click, Odoo Community Association (OCA)",
    "development_status": "Alpha",
    "maintainers": ["weinni2000"],
    "license": "AGPL-3",
    "installable": True,
    "depends": ["auth_native_app_base", "auth_passkey"],
    "external_dependencies": {"python": ["cryptography", "requests"]},
    "data": [
        "data/ir_config_parameter.xml",
        "views/auth_app_attest_key_views.xml",
    ],
}
