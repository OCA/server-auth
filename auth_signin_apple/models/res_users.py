# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

import requests

from odoo import fields, models

from .. import apple_id

_logger = logging.getLogger(__name__)

PARAM = "auth_signin_apple."


class ResUsers(models.Model):
    _inherit = "res.users"

    # Apple's own fields, not auth_oauth's oauth_provider_id/oauth_uid: a user has
    # only one of those, and the same person may sign in with Google too.
    apple_uid = fields.Char(
        string="Apple User ID",
        copy=False,
        index="btree_not_null",
        groups="base.group_system",
        help="The Apple ID this account signs in with (Sign in with Apple).",
    )
    apple_refresh_token = fields.Char(
        copy=False, prefetch=False, groups=fields.NO_ACCESS
    )
    # The client the refresh token belongs to: the app's bundle id or the website's
    # Services ID. Revoking needs the same one.
    apple_client_id = fields.Char(copy=False, groups=fields.NO_ACCESS)

    _uniq_apple_uid = models.Constraint(
        "unique(apple_uid)",
        "This Apple ID is already linked to another account.",
    )

    def _apple_client_secret(self, client_id):
        """The client secret for Apple's token and revoke endpoints, or None while
        the key is not set up."""
        params = self.env["ir.config_parameter"].sudo()
        team_id = params.get_str(PARAM + "team_id")
        key_id = params.get_str(PARAM + "key_id")
        private_key = params.get_str(PARAM + "private_key")
        if not (team_id and key_id and private_key and client_id):
            return None
        try:
            key = apple_id.load_private_key(private_key)
        except (ValueError, TypeError):
            _logger.error("The Sign in with Apple key (%s) can't be read", key_id)
            return None
        return apple_id.client_secret(team_id, key_id, key, client_id)

    def _apple_store_code(self, code, client_id, redirect_uri=None):
        """Exchanges the authorization code of a sign-in for Apple's refresh token,
        kept to revoke the sign-in when the account is deleted. Never fails the
        sign-in: without the key, or if Apple refuses, there is just no token."""
        self.ensure_one()
        secret = self._apple_client_secret(client_id)
        if not code or not secret:
            return
        try:
            tokens = apple_id.exchange_code(code, client_id, secret, redirect_uri)
        except requests.RequestException as error:
            _logger.warning(
                "Apple's refresh token for user %s could not be fetched: %s",
                self.id,
                error,
            )
            return
        if tokens.get("refresh_token"):
            self.sudo().write(
                {
                    "apple_refresh_token": tokens["refresh_token"],
                    "apple_client_id": client_id,
                }
            )

    def _apple_revoke(self):
        """Revokes the Apple sign-ins of these users at Apple, as App Store
        Guideline 5.1.1(v) requires when an account is deleted, and unlinks them."""
        for user in self.sudo():
            token, client_id = user.apple_refresh_token, user.apple_client_id
            if token and client_id:
                secret = user._apple_client_secret(client_id)
                if secret:
                    try:
                        apple_id.revoke(token, client_id, secret)
                        _logger.info("Apple sign-in of user %s revoked", user.id)
                    except requests.RequestException as error:
                        _logger.warning(
                            "Apple sign-in of user %s not revoked: %s", user.id, error
                        )
                else:
                    _logger.warning(
                        "Apple sign-in of user %s not revoked: no key set up", user.id
                    )
            if user.apple_uid or token:
                user.write(
                    {
                        "apple_uid": False,
                        "apple_refresh_token": False,
                        "apple_client_id": False,
                    }
                )

    def _deactivate_portal_user(self, **post):
        # Account deletion (e.g. the portal's "Delete account"). After super: it
        # refuses staff accounts.
        result = super()._deactivate_portal_user(**post)
        self._apple_revoke()
        return result
