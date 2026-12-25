# Copyright 2015 LasLabs Inc.
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

import time

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user


class TestResUsers(TransactionCase):
    def setUp(self):
        super().setUp()
        self.login = "foslabs@example.com"
        self.partner_vals = {
            "name": "Partner",
            "is_company": False,
            "email": self.login,
        }
        self.password = "asdQWE123$%^"
        self.vals = {
            "name": "User",
            "login": self.login,
            "password": self.password,
        }
        self.model_obj = self.env["res.users"]

    def _new_record(self):
        partner_id = self.env["res.partner"].create(self.partner_vals)
        self.vals["partner_id"] = partner_id.id
        return self.model_obj.create(self.vals)

    def test_password_write_date_is_saved_on_create(self):
        rec_id = self._new_record()
        self.assertTrue(
            rec_id.password_write_date,
            "Password write date was not saved to db.",
        )

    def test_password_write_date_is_updated_on_write(self):
        rec_id = self._new_record()
        old_write_date = rec_id.password_write_date
        time.sleep(2)
        rec_id.write({"password": "asdQWE123$%^2"})
        rec_id.invalidate_recordset()
        new_write_date = rec_id.password_write_date
        self.assertNotEqual(
            old_write_date,
            new_write_date,
            "Password write date was not updated on write.",
        )

    def test_does_not_update_write_date_if_password_unchanged(self):
        rec_id = self._new_record()
        old_write_date = rec_id.password_write_date
        time.sleep(2)
        rec_id.write({"name": "Luser"})
        rec_id.invalidate_recordset()
        new_write_date = rec_id.password_write_date
        self.assertEqual(
            old_write_date,
            new_write_date,
            "Password not changed but write date updated anyway.",
        )

    def test_check_password_returns_true_for_valid_password(self):
        rec_id = self._new_record()
        self.assertTrue(
            rec_id._check_password("asdQWE123$%^3"),
            "Password is valid but check failed.",
        )

    def test_check_password_raises_error_for_invalid_password(self):
        rec_id = self._new_record()
        with self.assertRaises(UserError):
            rec_id._check_password("password")

    def test_save_password_crypt(self):
        rec_id = self._new_record()
        self.assertEqual(
            1,
            len(rec_id.password_history_ids),
        )

    def test_password_history_access(self):
        """The history is only used by the module itself"""
        for group in ("base.group_user", "base.group_portal"):
            user = new_test_user(
                self.env, login=group, password=self.password, groups=group
            )
            self.assertEqual(len(user.password_history_ids), 1)
            user_self = user.with_user(user)
            with self.assertRaises(AccessError):
                user_self.env["res.users.pass.history"].search([])
            # Odoo renews outdated hashes with the rights of the user
            crypt = user._crypt_context().hash(self.password)
            user_self._set_encrypted_password(user.id, crypt)
            user.invalidate_recordset()
            self.assertEqual(len(user.password_history_ids), 2)
        # reading all fields of a user still works
        admin = self.env.ref("base.user_admin")
        self.assertNotIn("password_history_ids", admin.with_user(admin).read()[0])

    def test_check_password_crypt(self):
        """It should raise UserError if previously used"""
        rec_id = self._new_record()
        with self.assertRaises(UserError):
            rec_id.write({"password": self.password})

    def test_password_is_expired_if_record_has_no_write_date(self):
        rec_id = self._new_record()
        rec_id.write({"password_write_date": None})
        rec_id.invalidate_recordset()
        self.assertTrue(
            rec_id._password_has_expired(),
            "Record has no password write date but check failed.",
        )

    def test_an_old_password_is_expired(self):
        rec_id = self._new_record()
        old_write_date = "1970-01-01 00:00:00"
        rec_id.write({"password_write_date": old_write_date})
        rec_id.invalidate_recordset()
        self.assertTrue(
            rec_id._password_has_expired(),
            "Password is out of date but check failed.",
        )

    def test_a_new_password_is_not_expired(self):
        rec_id = self._new_record()
        self.assertFalse(
            rec_id._password_has_expired(),
            "Password was just created but has already expired.",
        )

    def test_validate_pass_reset_error(self):
        """It should throw UserError on reset inside min threshold"""
        rec_id = self._new_record()
        with self.assertRaises(UserError):
            rec_id._validate_pass_reset()

    def test_validate_pass_reset_allow(self):
        """It should allow reset pass when outside threshold"""
        rec_id = self._new_record()
        rec_id.password_write_date = "2016-01-01"
        self.assertEqual(
            True,
            rec_id._validate_pass_reset(),
        )

    def test_validate_pass_reset_zero(self):
        """It should allow reset pass when <= 0"""
        rec_id = self._new_record()
        self.env["ir.config_parameter"].sudo().set_param(
            "password_security.minimum_hours", 0
        )
        self.assertEqual(
            True,
            rec_id._validate_pass_reset(),
        )

    def test_absent_policy_param_disables_rule(self):
        """An absent policy param disables the rule, not reverts to a default

        The settings page deletes an ``ir.config_parameter`` when it is saved
        as 0, so a missing param must read as 0 (disabled) rather than fall
        back to a non-zero default. See OCA/server-auth#865.
        """
        icp = self.env["ir.config_parameter"].sudo()
        icp.search([("key", "=", "password_security.upper")]).unlink()
        params = self.model_obj._get_all_password_params()
        self.assertEqual(params["upper"], 0)

    def test_underscore_is_special_character(self):
        password_special = int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("password_security.special", default=1)
        )
        self.assertTrue(password_special)
        rec_id = self._new_record()
        rec_id._check_password("asdQWE12345_3")

    def test_user_with_admin_rights_can_create_users(self):
        demo = self.env.ref("base.user_demo")
        demo.groups_id |= self.env.ref("base.group_erp_manager")
        test1 = self.model_obj.with_user(demo).create(
            {
                "login": "test1",
                "name": "test1",
            }
        )
        test1.unlink()
