# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

from odoo import SUPERUSER_ID, api

# Font Awesome is not available in Odoo 20. The provider records are loaded
# with noupdate, so existing databases keep their old CSS class and would show
# a login button without icon.
OLD_CSS_CLASS = "fa fa-fw fa-windows"
NEW_CSS_CLASS = "o_auth_oauth_provider_icon o_microsoft_provider"


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in ("provider_azuread_multi", "provider_azuread_single"):
        provider = env.ref(f"auth_oidc.{xmlid}", raise_if_not_found=False)
        # leave alone anything the administrator customized
        if provider and provider.css_class == OLD_CSS_CLASS:
            provider.css_class = NEW_CSS_CLASS
