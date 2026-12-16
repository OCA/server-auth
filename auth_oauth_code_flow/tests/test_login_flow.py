# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import json
from contextlib import ExitStack
from urllib.parse import parse_qs, urlencode, urlsplit

from lxml import html

from odoo.tests import HttpCase, tagged
from odoo.tests.common import mute_logger

from ..utils import pkce_challenge
from .common import (
    EMAILS_URL,
    MODULE_LOGGER,
    TOKEN_URL,
    USER_URL,
    FakeHttp,
    make_response,
    without_foreign_overrides,
)


@tagged("post_install", "-at_install")
class TestLoginPageToCallback(HttpCase):
    """Browser-level flow: real /web/login page, then the real callback route."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["auth.oauth.provider"].search([]).write({"enabled": False})
        cls.provider = cls.env["auth.oauth.provider"].create(
            {
                "name": "GitHub e2e",
                "client_id": "e2e_client",
                "code_flow_client_secret": "e2e_secret",
                "use_code_flow": True,
                "auth_endpoint": "https://github.com/login/oauth/authorize",
                "code_flow_token_endpoint": TOKEN_URL,
                "validation_endpoint": USER_URL,
                "email_endpoint": EMAILS_URL,
                "scope": "read:user user:email",
                "token_endpoint_auth_method": "client_secret_post",
                "enabled": True,
                "body": "GitHub e2e",
            }
        )

    def setUp(self):
        super().setUp()
        # run against core + this addon only; coexistence with
        # other addons is covered by test_multi_token_compat
        stack = ExitStack()
        stack.enter_context(without_foreign_overrides(self.env["res.users"]))
        self.addCleanup(stack.close)

    def _auth_link(self):
        response = self.url_open("/web/login")
        self.assertEqual(response.status_code, 200)
        hrefs = html.fromstring(response.content).xpath("//a/@href")
        links = [h for h in hrefs if h.startswith(self.provider.auth_endpoint)]
        self.assertEqual(len(links), 1, "provider link not found on login page")
        return parse_qs(urlsplit(links[0]).query)

    def test_login_page_link_is_authorization_code_request(self):
        query = self._auth_link()
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["client_id"], ["e2e_client"])
        self.assertEqual(query["scope"], ["read:user user:email"])
        self.assertTrue(query["redirect_uri"][0].endswith("/auth_oauth/signin"))
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertTrue(query["code_challenge"][0])
        self.assertTrue(query["state"][0])

    def test_callback_completes_login_with_private_email(self):
        query = self._auth_link()
        http = FakeHttp(
            post=make_response({"access_token": "gho_e2e", "token_type": "bearer"}),
            get={
                USER_URL: make_response(
                    {"id": 424242, "login": "e2e-user", "name": "E2E", "email": None}
                ),
                EMAILS_URL: make_response(
                    [
                        {
                            "email": "e2e@example.com",
                            "primary": True,
                            "verified": True,
                            "visibility": "private",
                        }
                    ]
                ),
            },
        )
        with http.patched():
            response = self.url_open(
                "/auth_oauth/signin?"
                + urlencode({"code": "e2e_code", "state": query["state"][0]}),
                allow_redirects=False,
            )
        self.assertIn(response.status_code, (302, 303))
        self.assertNotIn("oauth_error", response.headers.get("Location", ""))
        (post,) = http.posts
        self.assertEqual(post["data"]["code"], "e2e_code")
        self.assertEqual(
            pkce_challenge(post["data"]["code_verifier"]), query["code_challenge"][0]
        )
        user = self.env["res.users"].search([("oauth_uid", "=", "424242")])
        self.assertEqual(user.login, "e2e@example.com")

    def test_callback_with_forged_state_is_denied(self):
        query = self._auth_link()
        state = json.loads(query["state"][0])
        state["n"] = "forged-nonce"
        http = FakeHttp(post=make_response({"access_token": "x"}))
        with mute_logger(MODULE_LOGGER), http.patched():
            response = self.url_open(
                "/auth_oauth/signin?"
                + urlencode({"code": "c", "state": json.dumps(state)}),
                allow_redirects=False,
            )
        self.assertIn("oauth_error", response.headers.get("Location", ""))
        self.assertEqual(http.posts, [])

    def test_shipped_github_button_has_its_icon_and_styles(self):
        """Odoo 20 has no Font Awesome: the icon is a CSS class with a
        background image, which must be on the button and in the bundle."""
        self.provider.enabled = False
        github = self.env.ref("auth_oauth_code_flow.provider_github")
        github.write(
            {
                "enabled": True,
                "client_id": "gh_id",
                "code_flow_client_secret": "gh_secret",
            }
        )
        response = self.url_open("/web/login")
        self.assertEqual(response.status_code, 200)
        page = html.fromstring(response.content)
        icons = page.xpath(
            f"//a[starts-with(@href, '{github.auth_endpoint}')]/i/@class"
        )
        self.assertEqual(len(icons), 1, "GitHub button not found on login page")
        self.assertIn("o_auth_oauth_provider_icon", icons[0].split())
        self.assertIn("o_github_provider", icons[0].split())
        css = ""
        for href in page.xpath("//link[@rel='stylesheet']/@href"):
            if "assets_frontend" in href:
                css += self.url_open(href).text
        self.assertIn(".o_github_provider", css)
        self.assertIn("data:image/svg+xml", css)
