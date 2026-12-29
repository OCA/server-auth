from odoo.tests import HOST, HttpCase, tagged


@tagged("post_install", "-at_install")
class TestFilterByDomain(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["auth.oauth.provider"].search([]).write({"enabled": False})
        Provider = cls.env["auth.oauth.provider"]
        values = {
            "client_id": "test",
            "auth_endpoint": "https://oauth.example.com/auth",
            "validation_endpoint": "https://oauth.example.com/validate",
            "enabled": True,
        }
        Provider.create(
            dict(
                values,
                name="Here",
                body="Login Here",
                allowed_domains=f"other.com, {HOST}",
            )
        )
        Provider.create(
            dict(
                values,
                name="Elsewhere",
                body="Login Elsewhere",
                allowed_domains="other.com",
            )
        )
        Provider.create(dict(values, name="Everywhere", body="Login Everywhere"))

    def test_login_page_shows_providers_of_the_domain(self):
        page = self.url_open("/web/login").text
        self.assertIn("Login Here", page)
        self.assertIn("Login Everywhere", page)
        self.assertNotIn("Login Elsewhere", page)
