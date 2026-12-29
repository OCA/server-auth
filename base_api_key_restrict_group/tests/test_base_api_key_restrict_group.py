# Copyright 2026 Moduon Team S.L.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)
import time
from datetime import timedelta
from unittest.mock import MagicMock, patch

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools.api_key import is_readonly_api_key

from odoo.addons.base.tests.common import BaseCommon


@tagged("post_install", "-at_install")
class TestBaseApiKeyRestrictGroup(BaseCommon):
    # Each test sets its own user
    _test_user_groups = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, "no_api_keys", "base.group_user")
        cls.allowed_user = new_test_user(
            cls.env,
            "api_keys",
            "base.group_user,base_api_key_restrict_group.group_api_key_generate",
        )
        cls.admin = new_test_user(cls.env, "api_keys_admin", "base.group_system")
        cls.tomorrow = fields.Datetime.now() + timedelta(days=1)

    def _apikeys(self, user):
        return self.env["res.users.apikeys"].with_user(user)

    def _keys_of(self, user):
        return self.env["res.users.apikeys"].search([("user_id", "=", user.id)])

    def _mock_request(self):
        """Simulate a request of a user that has just confirmed the password."""
        request = MagicMock(session={"identity-check-last": time.time()})
        return patch("odoo.addons.base.models.res_users.request", request)

    def _make_key(self, user, **context):
        wizard = (
            self.env["res.users.apikeys.description"]
            .with_user(user)
            .with_context(**context)
            .create({"name": "Test key"})
        )
        with self._mock_request():
            return wizard.make_key()

    def test_user_without_group(self):
        with self._mock_request(), self.assertRaises(AccessError):
            self.user.with_user(self.user).api_key_wizard()
        with self.assertRaises(AccessError):
            self._make_key(self.user)
        with self.assertRaises(AccessError):
            self._apikeys(self.user)._generate("rpc", "Test key", self.tomorrow)
        self.assertFalse(self._keys_of(self.user))

    def test_user_with_group(self):
        with self._mock_request():
            action = self.allowed_user.with_user(self.allowed_user).api_key_wizard()
        self.assertEqual(action["res_model"], "res.users.apikeys.description")
        self._make_key(self.allowed_user)
        self.assertEqual(len(self._keys_of(self.allowed_user)), 1)
        # The maximum duration still applies
        with self.assertRaises(ValidationError):
            self._apikeys(self.allowed_user)._generate("rpc", "Test key", None)

    def test_readonly_key(self):
        with self.assertRaises(AccessError):
            self._make_key(self.user, make_readonly_token=True)
        action = self._make_key(self.allowed_user, make_readonly_token=True)
        self.assertTrue(is_readonly_api_key(action["context"]["default_key"]))

    def test_light_user(self):
        self.assertFalse(self.allowed_user.has_group("base.group_user_regular"))

    def test_administrator(self):
        self._make_key(self.admin)
        self._apikeys(self.admin)._generate("rpc", "Persistent key", None)
        self.assertEqual(len(self._keys_of(self.admin)), 2)

    def test_exempted_keys(self):
        self._apikeys(self.user)._generate(
            "odoo.plugin.outlook", "Mail plugin", self.tomorrow
        )
        self._apikeys(self.user).sudo()._generate("rpc", "Sudo", self.tomorrow)
        self.assertEqual(len(self._keys_of(self.user)), 2)

    def test_programmatic_generation(self):
        self.env["ir.config_parameter"].set_bool(
            "base.enable_programmatic_api_keys", True
        )
        key = self._apikeys(self.user).sudo()._generate("rpc", "Old", self.tomorrow)
        with self.assertRaises(AccessError):
            self._apikeys(self.user).generate(key, "rpc", "New", self.tomorrow)
        key = self._apikeys(self.allowed_user)._generate("rpc", "Old", self.tomorrow)
        self.assertTrue(
            self._apikeys(self.allowed_user).generate(key, "rpc", "New", self.tomorrow)
        )

    def test_trusted_device(self):
        if "auth_totp.device" not in self.env:
            self.skipTest("auth_totp is not installed")
        device = self.env["auth_totp.device"].with_user(self.user).sudo()
        self.assertTrue(device._generate("browser", "Test device", self.tomorrow))

    def test_button_visibility(self):
        views = self.env.ref("base.view_users_form") | self.env.ref(
            "base.view_users_form_simple_modif"
        )
        for user, visible in (
            (self.user, False),
            (self.allowed_user, True),
            (self.admin, True),
        ):
            for view in views:
                with self.subTest(user=user.login, view=view.xml_id):
                    users = self.env["res.users"].with_user(user)
                    arch = users.get_view(view.id)["arch"]
                    self.assertEqual('name="api_key_wizard"' in arch, visible)

    def test_revoke_unauthorized_keys(self):
        self._apikeys(self.user).sudo()._generate("rpc", "Old", self.tomorrow)
        old_key = self._keys_of(self.user)
        self._apikeys(self.user)._generate(
            "odoo.plugin.outlook", "Mail plugin", self.tomorrow
        )
        self._apikeys(self.allowed_user)._generate("rpc", "Allowed", self.tomorrow)
        self._apikeys(self.admin)._generate("rpc", "Admin", self.tomorrow)
        server_action = self.env.ref(
            "base_api_key_restrict_group.action_unauthorized_apikeys"
        )
        with self.assertRaises(AccessError):
            server_action.with_user(self.user).run()
        action = server_action.with_user(self.admin).run()
        self.assertEqual(action["display_name"], "Unauthorized API Keys")
        listed_keys = self._apikeys(self.admin).search(action["domain"])
        users = self.user | self.allowed_user | self.admin
        self.assertEqual(
            listed_keys.filtered(lambda key: key.user_id in users), old_key
        )
        with self._mock_request():
            old_key.with_user(self.admin).remove()
        self.assertFalse(old_key.exists())
        self.assertEqual(self._keys_of(self.user).scope, "odoo.plugin.outlook")
