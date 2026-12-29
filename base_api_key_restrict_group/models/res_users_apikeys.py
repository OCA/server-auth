# Copyright 2026 Moduon Team S.L.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)
from odoo import api, fields, models
from odoo.exceptions import AccessError


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"

    @api.model
    def _can_generate(self, scope):
        """Whether the current user can generate a key for the given scope.

        Extend it to apply different rules to other kinds of keys.

        :param str|None scope: scope of the key. It is None for keys without scope
            and when the scope is not known yet, as when opening the wizard.
        """
        return (
            self.env.is_system()
            # The mail plugin generates its own keys, with the user's permissions
            or (scope or "").startswith("odoo.plugin.")
            or self.env.user.has_group(
                "base_api_key_restrict_group.group_api_key_generate"
            )
        )

    @api.model
    def _check_can_generate(self, scope):
        """Raise an error if the current user can't generate a key for the scope."""
        if not self._can_generate(scope):
            raise AccessError(
                self.env._(
                    "You are not allowed to generate API keys. "
                    "Ask an administrator for the permission."
                )
            )

    def _generate(self, scope, name, expiration_date, readonly=False):
        # All the native keys are generated here, whatever the origin
        self._check_can_generate(scope)
        return super()._generate(scope, name, expiration_date, readonly=readonly)

    @api.model
    def _action_unauthorized_keys(self):
        """List the keys that their owners couldn't generate now."""
        active_domain = [
            "|",
            ("expiration_date", "=", False),
            ("expiration_date", ">=", fields.Datetime.now()),
        ]
        keys = self.search(active_domain).filtered(
            lambda key: not key.with_user(key.user_id)._can_generate(key.scope)
        )
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "base.action_apikeys_admin"
        )
        name = self.env._("Unauthorized API Keys")
        action.update(name=name, display_name=name, domain=[("id", "in", keys.ids)])
        return action
