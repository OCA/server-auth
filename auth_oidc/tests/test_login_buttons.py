# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

from lxml import html

from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestLoginButtons(HttpCase):
    def test_microsoft_button_has_its_icon_and_styles(self):
        """Odoo 20 has no Font Awesome: the icon is a CSS class with a
        background image, which must be on the button and in the bundle."""
        self.env["auth.oauth.provider"].search([]).write({"enabled": False})
        azure = self.env.ref("auth_oidc.provider_azuread_multi")
        azure.write({"enabled": True, "client_id": "azure_client_id"})
        response = self.url_open("/web/login")
        self.assertEqual(response.status_code, 200)
        page = html.fromstring(response.content)
        icons = page.xpath(f"//a[starts-with(@href, '{azure.auth_endpoint}')]/i/@class")
        self.assertEqual(len(icons), 1, "Microsoft button not found on login page")
        self.assertIn("o_auth_oauth_provider_icon", icons[0].split())
        self.assertIn("o_microsoft_provider", icons[0].split())
        css = ""
        for href in page.xpath("//link[@rel='stylesheet']/@href"):
            if "assets_frontend" in href:
                css += self.url_open(href).text
        self.assertIn(".o_microsoft_provider", css)
        self.assertIn("data:image/svg+xml", css)
