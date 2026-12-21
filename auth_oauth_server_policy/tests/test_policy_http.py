# Copyright 2026 Dixmit (interactive client approval test scenarios from ai_oca_mcp).
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Test the pending and administrative approval flow over HTTP."""

import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from lxml import html

from odoo.tests.common import HttpCase, tagged

from odoo.addons.auth_oauth_server.tests import common

from ..models.oauth_server_client import LIMIT_PARAM, SOURCE_LIMIT_PARAM


@tagged("post_install", "-at_install")
class TestOAuthPolicyHttp(common.OAuthServerMixin, HttpCase):
    """Verify that the original controller remains responsible for consent."""

    @classmethod
    def setUpClass(cls):
        """Reuse the resource and user fixture of auth_oauth_server."""
        super().setUpClass()
        cls.setup_oauth_server()
        cls.clients = cls.env["oauth.server.client"]
        cls.params = cls.env["ir.config_parameter"].sudo()
        count = cls.clients.with_context(active_test=False).search_count(
            [("approval_state", "=", "pending")]
        )
        cls.params.set_param(LIMIT_PARAM, count + 50)
        cls.params.set_param(SOURCE_LIMIT_PARAM, 5)

    def url_open(self, *args, **kwargs):
        """Synchronize the shared test cursor around HTTP calls."""
        self.env.flush_all()
        response = super().url_open(*args, **kwargs)
        self.env.invalidate_all()
        return response

    def _register(self, name="Policy HTTP Client"):
        """Create a pending public client through the server's real DCR route."""
        response = self.url_open(
            "/oauth/register",
            data=json.dumps(
                {
                    "client_name": name,
                    "redirect_uris": [common.REDIRECT_URI],
                    "token_endpoint_auth_method": "none",
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return self.clients.search([("identifier", "=", response.json()["client_id"])])

    def _authorize_url(self, client, resource=None):
        """Build a valid authorization request for the selected resource."""
        verifier, challenge = common.pkce_pair()
        url = "/oauth/authorize?" + urlencode(
            {
                "client_id": client.identifier,
                "redirect_uri": common.REDIRECT_URI,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": (resource or self.resource).uri,
                "scope": "read",
                "state": "policy-state",
            }
        )
        return verifier, url

    def _decision(self, page, decision):
        """Submit the signed approval form with its CSRF token."""
        path = "/oauth/authorize/client-decision"
        form = html.fromstring(page.text).xpath(f"//form[@action='{path}']")[0]
        return self.url_open(
            path,
            data={
                "csrf_token": form.xpath("input[@name='csrf_token']/@value")[0],
                "consent": form.xpath("input[@name='consent']/@value")[0],
                "decision": decision,
            },
            allow_redirects=False,
        )

    def test_pending_user_cannot_approve_or_get_token(self):
        """A regular user only sees waiting and cannot exchange an OAuth code."""
        client = self._register()
        self.authenticate(self.user.login, self.user.login)
        _verifier, url = self._authorize_url(client)
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200, response.text)
        tree = html.fromstring(response.text)
        self.assertIn("not approved yet", response.text)
        self.assertFalse(
            tree.xpath("//form[@action='/oauth/authorize/client-decision']")
        )
        self.assertFalse(tree.xpath("//form[@action='/oauth/authorize/decision']"))
        # Verify that the endpoint itself rejects non-administrators.
        script = tree.xpath("//script[@id='web.layout.odooscript']/text()")[0]
        csrf_token = re.search(r'csrf_token:\s*"([^"]+)"', script).group(1)
        denied = self.url_open(
            "/oauth/authorize/client-decision",
            data={
                "csrf_token": csrf_token,
                "consent": "invalid",
                "decision": "approve",
            },
            allow_redirects=False,
        )
        self.assertEqual(denied.status_code, 400)
        self.assertIn("Administrator approval is required.", denied.text)
        self.assertEqual(client.approval_state, "pending")
        token = self.url_open(
            "/oauth/token",
            data={"client_id": client.identifier, "grant_type": "authorization_code"},
        )
        self.assertEqual(token.status_code, 401)
        self.assertEqual(token.json()["error"], "invalid_client")

    def test_admin_approval_resumes_original_consent_for_requested_resource(self):
        """Approval does not skip user consent or change the requested resource."""
        client = self._register()
        second = self.env["oauth.server.resource"].create(
            {
                "name": "Policy Second API",
                "path": "/policy_http_second",
                "scopes": "read",
            }
        )
        self.authenticate("admin", "admin")
        verifier, url = self._authorize_url(client, second)
        page = self.url_open(url)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertIn("Policy Second API", page.text)
        approved = self._decision(page, "approve")
        self.assertEqual(approved.status_code, 303, approved.text)
        self.assertEqual(client.approval_state, "approved")
        self.assertFalse(client.authorization_ids)
        self.assertEqual(
            urlsplit(approved.headers["Location"]).path, "/oauth/authorize"
        )
        # The administrative decision must never be accepted as user consent.
        approval_form = html.fromstring(page.text).xpath(
            "//form[@action='/oauth/authorize/client-decision']"
        )[0]
        invalid = self.url_open(
            "/oauth/authorize/decision",
            data={
                "csrf_token": approval_form.xpath("input[@name='csrf_token']/@value")[
                    0
                ],
                "consent": approval_form.xpath("input[@name='consent']/@value")[0],
                "decision": "approve",
            },
            allow_redirects=False,
        )
        self.assertEqual(invalid.status_code, 400, invalid.text)
        self.assertFalse(client.authorization_ids)
        consent = self.url_open(approved.headers["Location"])
        self.assertEqual(consent.status_code, 200, consent.text)
        self.assertIn("Policy Second API", consent.text)
        form = html.fromstring(consent.text).xpath(
            "//form[@action='/oauth/authorize/decision']"
        )[0]
        self.assertFalse(client.authorization_ids)
        result = self.url_open(
            "/oauth/authorize/decision",
            data={
                "csrf_token": form.xpath("input[@name='csrf_token']/@value")[0],
                "consent": form.xpath("input[@name='consent']/@value")[0],
                "decision": "approve",
            },
            allow_redirects=False,
        )
        self.assertEqual(result.status_code, 303, result.text)
        query = parse_qs(urlsplit(result.headers["Location"]).query)
        self.assertEqual(query["state"], ["policy-state"])
        token = self.url_open(
            "/oauth/token",
            data={
                "client_id": client.identifier,
                "grant_type": "authorization_code",
                "code": query["code"][0],
                "code_verifier": verifier,
                "redirect_uri": common.REDIRECT_URI,
                "resource": second.uri,
            },
        )
        self.assertEqual(token.status_code, 200, token.text)
        self.assertEqual(client.authorization_ids.resource_id, second)
        access_token = token.json()["access_token"]
        self.assertEqual(
            second._authenticate_bearer(access_token)[0],
            self.env.ref("base.user_admin").id,
        )
        with self.assertRaises(common.UnauthorizedInvalidToken):
            self.resource._authenticate_bearer(access_token)

    def test_admin_rejection_does_not_redirect_to_client(self):
        """Rejecting on the local page ends the request without an external redirect."""
        client = self._register()
        self.authenticate("admin", "admin")
        _verifier, url = self._authorize_url(client)
        page = self.url_open(url)
        result = self._decision(page, "reject")
        self.assertEqual(result.status_code, 400)
        self.assertEqual(client.approval_state, "rejected")
        self.assertNotIn("Location", result.headers)

    def test_changed_redirect_uris_invalidate_approval_form(self):
        """Do not approve a different set of redirects than the admin reviewed."""
        client = self._register()
        self.authenticate("admin", "admin")
        _verifier, url = self._authorize_url(client)
        page = self.url_open(url)
        client.redirect_uris = common.REDIRECT_URI + "\nhttps://other.example/cb"
        result = self._decision(page, "approve")
        self.assertEqual(result.status_code, 400)
        self.assertEqual(client.approval_state, "pending")
