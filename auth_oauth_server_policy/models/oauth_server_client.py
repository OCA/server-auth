# Copyright 2026 Dixmit (client approval and registration limits from ai_oca_mcp).
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Client registration and approval policy for auth_oauth_server.

Adapted from OCA/ai#172, without importing its authorization server.
"""

from collections import Counter
from datetime import timezone
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.auth_oauth_server.exceptions import OAuthError
from odoo.addons.auth_oauth_server.models.oauth_server_client import MAX_NAME_LENGTH

MAX_PENDING_CLIENTS = 50
MAX_PENDING_PER_SOURCE = 5
LIMIT_PARAM = "auth_oauth_server_policy.max_pending_clients"
SOURCE_LIMIT_PARAM = "auth_oauth_server_policy.max_pending_per_source"
AUTO_APPROVE_PARAM = "auth_oauth_server_policy.cimd_auto_approve_domains"
APPROVAL_ACTIVITY = "auth_oauth_server_policy.mail_activity_type_client_approval"


class OAuthServerClient(models.Model):
    """Apply approval policy without changing the underlying OAuth client model."""

    _name = "oauth.server.client"
    _inherit = ["oauth.server.client", "mail.thread", "mail.activity.mixin"]

    approval_state = fields.Selection(
        [
            ("pending", "Waiting for approval"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ],
        required=True,
        readonly=True,
        default="pending",
        copy=False,
        index=True,
    )
    registration_source = fields.Char(
        readonly=True,
        copy=False,
        index=True,
        help="The address the client registered from.",
    )

    def _is_registration_available(self):
        """Check the original server policy independently of client approval."""
        return super()._is_enabled()

    def _is_enabled(self):
        """Require approval wherever the original server checks client eligibility."""
        return super()._is_enabled() and self.approval_state == "approved"

    @api.model
    def _is_auto_approved_cimd(self, identifier):
        """Match only explicitly configured CIMD auto-approval domains."""
        try:
            hostname = (urlsplit(identifier or "").hostname or "").lower()
        except (ValueError, TypeError):
            return False
        value = self.env["ir.config_parameter"].sudo().get_param(AUTO_APPROVE_PARAM, "")
        domains = [domain.strip().lower().lstrip(".") for domain in value.split(",")]
        return (
            bool(hostname)
            and self._is_trusted_metadata_host(hostname)
            and any(
                hostname == domain or hostname.endswith("." + domain)
                for domain in domains
                if domain
            )
        )

    @api.model
    def _lock_pending_admission(self):
        """Serialize client admission using the existing global limit parameter."""
        self.env["ir.config_parameter"].flush_model(["key", "value"])

        # A row update forces stale repeatable-read transactions to retry.
        self.env.cr.execute(
            "UPDATE ir_config_parameter SET value = value "
            "WHERE key = %s RETURNING value",
            (LIMIT_PARAM,),
        )
        result = self.env.cr.fetchone()
        if not result:
            raise OAuthError(
                "temporarily_unavailable", "Invalid client policy limits.", 503
            )
        return result[0]

    @api.model
    def _check_pending_limits(self, vals_list):
        """Enforce the global and per-source limits on pending clients."""
        pending = [vals for vals in vals_list if vals["approval_state"] == "pending"]
        if not pending:
            return

        clients = self.sudo().with_context(active_test=False)
        domain = [("approval_state", "=", "pending")]
        params = self.env["ir.config_parameter"].sudo()

        try:
            limit = int(self._lock_pending_admission())
            source_limit = int(
                params.get_param(SOURCE_LIMIT_PARAM, MAX_PENDING_PER_SOURCE)
            )
        except (ValueError, TypeError) as error:
            raise OAuthError(
                "temporarily_unavailable", "Invalid client policy limits.", 503
            ) from error

        if min(limit, source_limit) <= 0:
            raise OAuthError(
                "temporarily_unavailable", "Invalid client policy limits.", 503
            )

        error = OAuthError(
            "temporarily_unavailable", "Too many clients are waiting for approval.", 429
        )

        if clients.search_count(domain) + len(pending) > limit:
            raise error

        sources = Counter(
            vals["registration_source"]
            for vals in pending
            if vals["registration_source"]
        )
        for source, count in sources.items():
            if (
                clients.search_count(domain + [("registration_source", "=", source)])
                + count
                > source_limit
            ):
                raise error

    @api.model_create_multi
    def create(self, vals_list):
        """Assign approval status and enforce admission before creating clients."""
        vals_list = [dict(vals) for vals in vals_list]
        default_type = self.default_get(["registration_type"])["registration_type"]
        for vals in vals_list:
            kind = vals.setdefault("registration_type", default_type)
            auto_approved = kind == "metadata_document" and self._is_auto_approved_cimd(
                vals.get("identifier")
            )
            vals["approval_state"] = (
                "approved" if kind == "manual" or auto_approved else "pending"
            )
            vals["registration_source"] = (
                self.env.context.get("oauth_policy_source")
                if kind != "manual"
                else False
            )
        self._check_pending_limits(vals_list)
        clients = super().create(vals_list)
        clients._notify_pending()
        return clients

    def _notify_pending(self):
        """Schedule a single approval activity for the configured administrator."""
        activity_type = self.env.ref(APPROVAL_ACTIVITY)
        admins = self.env.ref("base.group_system").sudo().users.filtered("active")
        responsible = activity_type.sudo().default_user_id
        if responsible not in admins:
            responsible = admins.sorted("id")[:1]
        if not responsible:
            return
        pending = self.sudo().filtered(
            lambda record: record.active and record.approval_state == "pending"
        )
        for client in pending:
            if not client.activity_search([APPROVAL_ACTIVITY]):
                client.activity_schedule(
                    APPROVAL_ACTIVITY,
                    user_id=responsible.id,
                    summary=_("Review OAuth client"),
                )

    def _check_policy_admin(self):
        """Restrict approval decisions to system administrators."""
        if not self.env.is_system():
            raise AccessError(
                _("Only an administrator can approve or reject OAuth clients.")
            )

    def write(self, vals):
        """Close approval activities and revoke authorizations on rejection."""
        if "approval_state" in vals:
            self._check_policy_admin()
        result = super().write(vals)
        if vals.get("approval_state") in ("approved", "rejected"):
            self.sudo().activity_unlink([APPROVAL_ACTIVITY])
        if vals.get("approval_state") == "rejected":
            authorizations = self.sudo().authorization_ids.filtered(
                lambda record: not record.revoked
            )
            authorizations.action_revoke()
        return result

    def action_approve(self):
        """Approve a client; previously revoked authorizations stay revoked."""
        self._check_policy_admin()
        return self.sudo().write({"approval_state": "approved"})

    def action_reject(self):
        """Reject a client and permanently revoke its current authorizations."""
        self._check_policy_admin()
        return self.sudo().write({"approval_state": "rejected"})

    @api.model
    def _get_for_authorization(self, identifier):
        """Allow pending dynamic clients to reach the local approval screen only."""
        try:
            client = super()._get_for_authorization(identifier)
        except OAuthError as error:
            if error.error != "invalid_client":
                raise
            client = self.search(
                [
                    ("identifier", "=", identifier),
                    ("registration_type", "=", "dynamic"),
                    ("approval_state", "=", "pending"),
                ],
                limit=1,
            )
            if not client or not client._is_registration_available():
                raise
        if client.approval_state == "rejected":
            raise OAuthError("unauthorized_client", "This application was rejected.")
        return client

    @api.model
    def _get_metadata_document_client(self, url, client):
        """Keep rejected clients blocked and approve explicitly trusted CIMD clients."""
        if client and client.approval_state == "rejected":
            raise OAuthError("unauthorized_client", "This application was rejected.")
        client = super()._get_metadata_document_client(url, client)
        if client.approval_state == "pending" and self._is_auto_approved_cimd(url):
            client.action_approve()
        return client

    @api.model
    def _find_reusable_public_client(self, metadata):
        """Find an identical public DCR client only for valid registration metadata.

        The base module has no creation hook; invalid or non-public requests
        always go through its original registration method and error handling.
        """
        if (
            not isinstance(metadata, dict)
            or metadata.get("token_endpoint_auth_method") != "none"
        ):
            return self.browse()
        uris = metadata.get("redirect_uris")
        if not self._are_valid_redirect_uris(uris):
            return self.browse()
        grants = metadata.get("grant_types", ["authorization_code"])
        if (
            not isinstance(grants, list)
            or not all(isinstance(grant, str) for grant in grants)
            or "authorization_code" not in grants
            or not set(grants) <= {"authorization_code", "refresh_token"}
            or metadata.get("response_types", ["code"]) != ["code"]
        ):
            return self.browse()
        name = metadata.get("client_name") or urlsplit(uris[0]).hostname
        if not isinstance(name, str) or len(name) > MAX_NAME_LENGTH:
            return self.browse()
        self._lock_pending_admission()
        return self.with_context(active_test=False).search(
            [
                ("registration_type", "=", "dynamic"),
                ("client_type", "=", "public"),
                ("name", "=", name),
                ("redirect_uris", "=", "\n".join(uris)),
            ],
            order="id",
            limit=1,
        )

    @api.model
    def _register_dynamic(self, metadata):
        """Reuse an identical public client; let the base register all other clients."""
        client = self._find_reusable_public_client(metadata)
        if not client:
            return super()._register_dynamic(metadata)
        response = {
            "client_id": client.identifier,
            "client_id_issued_at": int(
                client.create_date.replace(tzinfo=timezone.utc).timestamp()
            ),
            "client_name": client.name,
            "redirect_uris": client._get_redirect_uris(),
            "grant_types": metadata.get("grant_types", ["authorization_code"]),
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
        if client.client_uri:
            response["client_uri"] = client.client_uri
        return response
