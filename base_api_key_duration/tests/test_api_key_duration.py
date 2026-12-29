# Copyright 2026 Therp BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase
from odoo.tests.common import new_test_user


class TestApiKeyDuration(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.group = cls.env["res.groups"].create(
            {
                "name": "Unlimited API key duration test",
                "api_key_allow_unlimited_duration": True,
            }
        )
        cls.user = new_test_user(cls.env, login="api_key_duration_user")
        cls.allowed_user = new_test_user(cls.env, login="api_key_duration_allowed")
        cls.allowed_user.write({"group_ids": [Command.link(cls.group.id)]})
        cls.keys = cls.env["res.users.apikeys"]
        cls.wizard = cls.env["res.users.apikeys.description"]
        cls.soon = fields.Datetime.now() + timedelta(hours=2)
        cls.later = fields.Datetime.now() + timedelta(days=3650)
        cls.past = fields.Datetime.now() - timedelta(days=1)

    def _durations(self, user):
        return dict(self.wizard.with_user(user)._selection_duration())

    def test_regular_user_preserves_limits(self):
        keys = self.keys.with_user(self.user)
        self.assertIn("-1", self._durations(self.user))
        self.assertNotIn("0", self._durations(self.user))
        keys._check_expiration_date(self.soon)
        for date in (False, self.later, self.past):
            with self.subTest(date=date), self.assertRaises(ValidationError):
                keys._check_expiration_date(date)

    def test_permitted_user_can_create_persistent_key(self):
        keys = self.keys.with_user(self.allowed_user)
        self.assertIn("0", self._durations(self.allowed_user))
        for date in (False, self.later):
            key = keys._generate("rpc", "Duration QA", date)
            self.assertEqual(
                keys._check_credentials(scope="rpc", key=key),
                self.allowed_user.id,
            )
        with self.assertRaises(ValidationError):
            keys._check_expiration_date(self.past)

    def test_regular_user_custom_date(self):
        wizard = self.wizard.with_user(self.user)
        record = wizard.create(
            {
                "name": "Custom date",
                "duration": "-1",
                "custom_expiration_date": self.soon,
            }
        )
        self.assertEqual(record.expiration_date, self.soon)
        with self.assertRaises(ValidationError):
            wizard.create(
                {
                    "name": "Invalid date",
                    "duration": "-1",
                    "custom_expiration_date": self.later,
                }
            )
        with self.assertRaises(ValidationError):
            wizard.create({"name": "No date", "duration": "-1"})

    def test_permitted_user_custom_and_never(self):
        wizard = self.wizard.with_user(self.allowed_user)
        record = wizard.create(
            {
                "name": "Custom date",
                "duration": "-1",
                "custom_expiration_date": self.later,
            }
        )
        self.assertEqual(record.expiration_date, self.later)
        for duration in ("-1", "0"):
            record = wizard.create({"name": "No date", "duration": duration})
            self.assertFalse(record.expiration_date)

    def test_permission_is_not_self_service(self):
        with self.assertRaises(AccessError):
            self.group.with_user(self.user).write(
                {"api_key_allow_unlimited_duration": True}
            )

    def test_administrator_keeps_native_never_option(self):
        admin = self.env.ref("base.user_admin")
        self.assertIn("0", self._durations(admin))
        self.keys.with_user(admin)._check_expiration_date(False)
