# Copyright 2026 Dixmit (client approval test scenarios from ai_oca_mcp).
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Test client approval, admission limits and native OAuth resource validation."""

from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auth_oauth_server import utils
from odoo.addons.auth_oauth_server.exceptions import OAuthError
from odoo.addons.auth_oauth_server.tests import common

from ..models.oauth_server_client import (
    APPROVAL_ACTIVITY,
    AUTO_APPROVE_PARAM,
    LIMIT_PARAM,
    SOURCE_LIMIT_PARAM,
)


@tagged("post_install", "-at_install")
class TestOAuthClientPolicy(common.OAuthServerMixin, TransactionCase):
    """Exercise the policy without replacing any base test fixture."""

    @classmethod
    def setUpClass(cls):
        """Reuse the base server's fixtures and isolate policy limits."""
        super().setUpClass()
        cls.setup_oauth_server()
        cls.clients = cls.env["oauth.server.client"]
        cls.server = cls.env["oauth.server"]
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_param(AUTO_APPROVE_PARAM, False)
        cls.params.set_param(SOURCE_LIMIT_PARAM, 5)
        cls.pending_count = cls.clients.with_context(active_test=False).search_count(
            [("approval_state", "=", "pending")]
        )
        cls.params.set_param(LIMIT_PARAM, cls.pending_count + 50)

    def assertOAuthError(self, error, function, *args, **kwargs):
        """Assert the OAuth error returned by a model method."""
        with self.assertRaises(OAuthError) as raised:
            function(*args, **kwargs)
        self.assertEqual(raised.exception.error, error)
        return raised.exception

    def _register(self, name="Policy Desktop", source="198.51.100.10", **metadata):
        """Register through the original DCR entry point, with a source address."""
        values = {
            "client_name": name,
            "redirect_uris": [common.REDIRECT_URI],
            "token_endpoint_auth_method": "none",
            **metadata,
        }
        result = self.clients.with_context(
            oauth_policy_source=source
        )._register_dynamic(values)
        client = self.clients.with_context(active_test=False).search(
            [("identifier", "=", result["client_id"])]
        )
        return client, result

    def _document(self, url):
        """Resolve a CIMD client with mocked public DNS and metadata."""
        document = {
            "client_id": url,
            "client_name": "Policy Document",
            "redirect_uris": [common.REDIRECT_URI],
            "token_endpoint_auth_method": "none",
        }
        with (
            mock.patch.object(utils, "resolve_host", return_value={"93.184.216.34"}),
            mock.patch.object(
                utils, "fetch_metadata_document", return_value=(document, "max-age=600")
            ),
        ):
            clients = self.clients.with_context(oauth_policy_source="198.51.100.20")
            return clients._get_for_authorization(url)

    def test_manual_client_is_approved(self):
        """Manual clients remain usable without an additional approval step."""
        self.assertEqual(self.client.approval_state, "approved")
        self.assertTrue(self.client._is_enabled())
        self.assertFalse(self.client.activity_search([APPROVAL_ACTIVITY]))

    def test_public_registration_pending_and_reuse(self):
        """Repeated public registration returns the existing client and activity."""
        client, first = self._register()
        same, second = self._register()
        self.assertEqual(client, same)
        self.assertEqual(first["client_id"], second["client_id"])
        self.assertEqual(client.approval_state, "pending")
        self.assertEqual(client.registration_source, "198.51.100.10")
        self.assertEqual(len(client.activity_search([APPROVAL_ACTIVITY])), 1)
        self.assertNotIn("client_secret", second)
        client.action_approve()
        self.assertEqual(self._register()[0], client)
        self.assertFalse(client.activity_search([APPROVAL_ACTIVITY]))

    def test_repeated_registration_still_validates_metadata(self):
        """An existing public client cannot bypass the original DCR validation."""
        self._register()
        for metadata in (
            {"grant_types": ["client_credentials"]},
            {"grant_types": ["authorization_code", {}]},
            {"response_types": ["token"]},
        ):
            with self.subTest(metadata=metadata):
                self.assertOAuthError(
                    "invalid_client_metadata", self._register, **metadata
                )

    def test_confidential_clients_are_not_reused(self):
        """Confidential registration generates independent IDs and secrets."""
        first, result_first = self._register(
            token_endpoint_auth_method="client_secret_basic"
        )
        second, result_second = self._register(
            token_endpoint_auth_method="client_secret_basic"
        )
        self.assertNotEqual(first, second)
        self.assertNotEqual(
            result_first["client_secret"], result_second["client_secret"]
        )
        self.assertEqual(first.approval_state, "pending")
        self.assertOAuthError(
            "invalid_client",
            self.server._authenticate_client,
            first.identifier,
            result_first["client_secret"],
        )
        first.action_approve()
        self.assertEqual(
            self.server._authenticate_client(
                first.identifier, result_first["client_secret"]
            ),
            first,
        )
        self.assertOAuthError(
            "invalid_client",
            self.server._authenticate_client,
            first.identifier,
            result_second["client_secret"],
        )

    def test_pending_client_cannot_get_authorization(self):
        """Pending clients may reach the approval screen but cannot receive tokens."""
        client, _result = self._register()
        self.assertEqual(self.clients._get_for_authorization(client.identifier), client)
        self.assertFalse(client._is_enabled())
        self.assertOAuthError(
            "invalid_request",
            self.server._approve,
            {"client": client.id, "resource": self.resource.id},
            self.user,
        )
        self.assertOAuthError(
            "invalid_client", self.server._authenticate_client, client.identifier, None
        )
        self.assertOAuthError("invalid_request", self.approve, client=client)

    def test_registration_disabled_still_blocks_pending(self):
        """Approval policy never bypasses the base DCR switch."""
        client, _result = self._register()
        self.params.set_param("auth_oauth_server.dcr_enabled", False)
        self.assertOAuthError(
            "invalid_client", self.clients._get_for_authorization, client.identifier
        )
        client.action_approve()
        self.assertFalse(client._is_enabled())

    def test_global_limit_and_reuse_at_capacity(self):
        """A repeat remains possible even when no new pending client fits."""
        self.params.set_param(LIMIT_PARAM, self.pending_count + 1)
        client, _result = self._register()
        self.assertEqual(self._register()[0], client)
        error = self.assertOAuthError(
            "temporarily_unavailable", self._register, "Another"
        )
        self.assertEqual(error.status, 429)
        client.action_approve()
        self.assertEqual(self._register("Another")[0].approval_state, "pending")

    def test_per_source_limit(self):
        """Limit clients from one address without restricting another address."""
        self.params.set_param(SOURCE_LIMIT_PARAM, 1)
        self._register(source="198.51.100.41")
        error = self.assertOAuthError(
            "temporarily_unavailable", self._register, "Second", source="198.51.100.41"
        )
        self.assertEqual(error.status, 429)
        other, _result = self._register("Second", source="198.51.100.42")
        self.assertEqual(other.approval_state, "pending")

    def test_cimd_auto_approval_uses_explicit_domains(self):
        """Trust the configured host and its subdomains, not lookalike hosts."""
        self.params.set_param(AUTO_APPROVE_PARAM, "example.com")
        for host in ("example.com", "app.example.com", "example.com.other.test"):
            with self.subTest(host=host):
                client = self._document(f"https://{host}/client.json")
                expected = "pending" if host.endswith(".other.test") else "approved"
                self.assertEqual(client.approval_state, expected)

    def test_cimd_allowlist_remains_authoritative(self):
        """An auto-approval domain cannot override the base CIMD allowlist."""
        self.params.set_param(
            "auth_oauth_server.cimd_trusted_domains", "allowed.example"
        )
        self.params.set_param(AUTO_APPROVE_PARAM, "other.example")
        self.assertOAuthError(
            "invalid_client", self._document, "https://other.example/client.json"
        )

    def test_cimd_pending_auto_approval_after_configuration(self):
        """An existing pending CIMD client is approved when explicitly trusted."""
        url = "https://app.example.com/client.json"
        pending = self._document(url)
        self.assertEqual(pending.approval_state, "pending")
        self.assertEqual(len(pending.activity_search([APPROVAL_ACTIVITY])), 1)
        self.params.set_param(AUTO_APPROVE_PARAM, "example.com")
        self.assertEqual(self._document(url), pending)
        self.assertEqual(pending.approval_state, "approved")
        self.assertFalse(pending.activity_search([APPROVAL_ACTIVITY]))

    def test_only_admin_decides(self):
        """An ordinary internal user cannot approve or reject clients."""
        client, _result = self._register()
        for action in ("action_approve", "action_reject"):
            with self.assertRaises(AccessError):
                getattr(client.with_user(self.user), action)()
        self.assertEqual(client.approval_state, "pending")

    def test_reject_revokes_and_reapprove_does_not_restore(self):
        """Rejection permanently revokes the client's existing authorizations."""
        client, _result = self._register()
        client.action_approve()
        authorization, tokens = self.tokens(client=client)
        self.assertEqual(self.check_token(tokens["access_token"]), self.user.id)
        client.action_reject()
        self.assertTrue(authorization.revoked)
        self.assertOAuthError(
            "invalid_client", self.server._authenticate_client, client.identifier, None
        )
        client.action_approve()
        with self.assertRaises(common.UnauthorizedInvalidToken):
            self.check_token(tokens["access_token"])
        self.assertOAuthError(
            "invalid_grant", self.refresh, tokens["refresh_token"], client=client
        )
        self.assertEqual(self._register()[0], client)

    def test_original_cleanup_keeps_its_lifetime(self):
        """Pending clients without authorizations retain the base 24-hour cleanup."""
        client, _result = self._register()
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE oauth_server_client SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=2), client.id),
        )
        client.invalidate_recordset(["create_date"])
        self.clients._gc_unused_clients()
        self.assertFalse(client.exists())
        self.assertTrue(self.client.exists())

    def test_resource_selection_and_token_audience(self):
        """The policy uses the original resource selection and audience checks."""
        second = self.env["oauth.server.resource"].create(
            {"name": "Other API", "path": "/policy_other", "scopes": "read"}
        )
        resources = self.env["oauth.server.resource"]
        self.assertEqual(resources._get_for_request(second.uri), second)
        self.assertOAuthError("invalid_target", resources._get_for_request, None)
        self.assertOAuthError(
            "invalid_target", resources._get_for_request, common.ISSUER + "/unknown"
        )
        _authorization, tokens = self.tokens()
        with self.assertRaises(common.UnauthorizedInvalidToken):
            self.check_token(tokens["access_token"], resource=second)

    def test_cached_cimd_respects_current_allowlist(self):
        """Do not auto-approve a cached CIMD client outside the current allowlist."""
        url = "https://app.example.com/client.json"
        client = self._document(url)
        self.assertEqual(client.approval_state, "pending")

        self.params.set_param(
            "auth_oauth_server.cimd_trusted_domains", "allowed.example"
        )
        self.params.set_param(AUTO_APPROVE_PARAM, "example.com")

        self.assertEqual(self._document(url), client)
        self.assertEqual(client.approval_state, "pending")

    def test_invalid_pending_limits(self):
        """Reject registration when a configured limit is invalid."""
        for key in (LIMIT_PARAM, SOURCE_LIMIT_PARAM):
            original = self.params.get_param(key)
            for value in ("invalid", "0"):
                with self.subTest(parameter=key, value=value):
                    self.params.set_param(key, value)
                    error = self.assertOAuthError(
                        "temporarily_unavailable", self._register
                    )
                    self.assertEqual(error.status, 503)
            self.params.set_param(key, original)

    def test_missing_global_limit_fails_closed(self):
        """Reject self-registration when the admission lock row is missing."""
        self._register()
        self.params.set_param(LIMIT_PARAM, False)

        for method in ("none", "client_secret_basic"):
            with self.subTest(auth_method=method):
                error = self.assertOAuthError(
                    "temporarily_unavailable",
                    self._register,
                    token_endpoint_auth_method=method,
                )
                self.assertEqual(error.status, 503)
