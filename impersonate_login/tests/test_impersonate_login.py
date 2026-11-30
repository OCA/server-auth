# Copyright 2024 360ERP (<https://www.360erp.com>)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)

import json
from uuid import uuid4

from odoo import fields
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestImpersonateLogin(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.demo_login = "impersonate_demo"
        # Strong enough for password_security, which lands in the same
        # database on the CI and enforces its policy on every user.
        cls.demo_password = "Demo!2345"
        # Admin always exists; ensure it can impersonate and has a known password
        cls.admin_user = cls.env.ref("base.user_admin")
        # Make sure admin can use the feature (group check in session info)
        group_imp = cls.env.ref("impersonate_login.group_impersonate_login")
        if group_imp not in cls.admin_user.group_ids:
            cls.admin_user.write({"group_ids": [fields.Command.link(group_imp.id)]})

        group_user = cls.env.ref("base.group_user")
        contact_creation = cls.env.ref("base.group_partner_manager")

        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.demo_user = Users.search([("login", "=", cls.demo_login)], limit=1)
        if not cls.demo_user:
            cls.demo_user = Users.create(
                {
                    "name": "Demo User",
                    "login": cls.demo_login,
                    "password": cls.demo_password,
                    "group_ids": [
                        fields.Command.set([group_user.id, contact_creation.id])
                    ],
                }
            )
        else:
            cls.demo_user.with_context(no_reset_password=True).write(
                {"password": cls.demo_password}
            )
            if group_user not in cls.demo_user.group_ids:
                cls.demo_user.write({"group_ids": [fields.Command.link(group_user.id)]})
            if contact_creation not in cls.demo_user.group_ids:
                cls.demo_user.write(
                    {"group_ids": [fields.Command.link(contact_creation.id)]}
                )

    def _impersonate_user(self, user):
        response = self.url_open(
            "/web/dataset/call_button",
            data=json.dumps(
                {
                    "params": {
                        "model": "res.users",
                        "method": "impersonate_login",
                        "args": [user.id],
                        "kwargs": {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _action_impersonate_login(self):
        response = self.url_open(
            "/web/dataset/call_button",
            data=json.dumps(
                {
                    "params": {
                        "model": "res.users",
                        "method": "action_impersonate_login",
                        "args": [],
                        "kwargs": {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _get_session_info(self):
        response = self.url_open(
            "/web/session/get_session_info",
            data=json.dumps(dict(jsonrpc="2.0", method="call", id=str(uuid4()))),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_01_admin_impersonates_user_demo(self):
        """Admin user impersonates Demo user"""
        # Login as admin
        self.authenticate(user="admin", password="admin")
        self.assertEqual(self.session.uid, self.admin_user.id)

        # Check get_session_info()
        data = self._get_session_info()
        result = data["result"]
        self.assertEqual(result["username"], self.admin_user.login)
        self.assertTrue(result["is_system"])
        self.assertTrue(result["is_admin"])
        self.assertTrue(result["is_impersonate_user"])
        self.assertFalse(result["impersonate_from_uid"])

        # Switch Login button
        data = self._action_impersonate_login()
        result = data["result"]
        self.assertEqual(result["target"], "new")

        # Impersonate demo user
        data = self._impersonate_user(self.demo_user)
        result = data["result"]
        self.assertEqual(result["tag"], "reload")

        # Check get_session_info()
        data = self._get_session_info()
        result = data["result"]
        self.assertEqual(result["username"], self.demo_user.login)
        self.assertFalse(result["is_system"])
        self.assertFalse(result["is_admin"])
        self.assertFalse(result["is_impersonate_user"])
        self.assertEqual(result["impersonate_from_uid"], self.admin_user.id)

        # Check impersonate log
        log1 = self.env["impersonate.log"].search([], order="id desc", limit=1)
        self.assertTrue(log1.date_start)
        self.assertFalse(log1.date_end)

        # Impersonate demo user again: error
        with mute_logger("odoo.http"):
            data = self._impersonate_user(self.demo_user)
        result = data["error"]
        self.assertEqual(
            result["data"]["message"], "You are already Logged as another user."
        )

        # Back to original user
        data = self._impersonate_user(self.admin_user)
        result = data["result"]
        self.assertEqual(result["tag"], "reload")

        # Check get_session_info()
        data = self._get_session_info()
        result = data["result"]
        self.assertEqual(result["username"], self.admin_user.login)
        self.assertTrue(result["is_system"])
        self.assertTrue(result["is_admin"])
        self.assertTrue(result["is_impersonate_user"])
        self.assertFalse(result["impersonate_from_uid"])

        # Check impersonate log
        log2 = self.env["impersonate.log"].search([], order="id desc", limit=1)
        self.assertEqual(log1, log2)
        self.assertTrue(log1.date_start)
        self.assertTrue(log1.date_end)

    def test_02_user_demo_impersonates_admin(self):
        """Demo user impersonates Admin user"""
        # Login as demo user
        self.authenticate(user=self.demo_login, password=self.demo_password)
        self.assertEqual(self.session.uid, self.demo_user.id)

        # Check get_session_info()
        data = self._get_session_info()
        result = data["result"]
        self.assertFalse(result["is_impersonate_user"])
        self.assertFalse(result["impersonate_from_uid"])

        # Impersonate demo user: is already current user
        self.demo_user.group_ids += self.env.ref(
            "impersonate_login.group_impersonate_login"
        )
        with mute_logger("odoo.http"):
            data = self._impersonate_user(self.demo_user)
        result = data["error"]
        self.assertEqual(result["data"]["message"], "It's you.")

        # Impersonate admin user
        data = self._impersonate_user(self.admin_user)
        result = data["result"]
        self.assertEqual(result["tag"], "reload")

        # Check get_session_info()
        data = self._get_session_info()
        result = data["result"]
        self.assertEqual(result["username"], self.admin_user.login)
        self.assertTrue(result["is_system"])
        self.assertTrue(result["is_admin"])
        self.assertTrue(result["is_impersonate_user"])
        self.assertEqual(result["impersonate_from_uid"], self.demo_user.id)

        # Impersonate admin user again: error
        with mute_logger("odoo.http"):
            data = self._impersonate_user(self.admin_user)
        result = data["error"]
        self.assertEqual(
            result["data"]["message"], "You are already Logged as another user."
        )

        # Back to original user
        data = self._impersonate_user(self.demo_user)
        result = data["result"]
        self.assertEqual(result["tag"], "reload")

        # Check get_session_info()
        data = self._get_session_info()
        result = data["result"]
        self.assertEqual(result["username"], self.demo_user.login)
        self.assertFalse(result["is_system"])
        self.assertFalse(result["is_admin"])
        self.assertTrue(result["is_impersonate_user"])
        self.assertFalse(result["impersonate_from_uid"])

    def test_03_create_uid(self):
        """Check the create_uid of records created
        during an impersonated session"""
        # Login as admin
        self.authenticate(user="admin", password="admin")

        # Impersonate demo user and create a contact
        self._impersonate_user(self.demo_user)

        response = self.url_open(
            "/web/dataset/call_kw/res.partner/web_save",
            data=json.dumps(
                {
                    "params": {
                        "model": "res.partner",
                        "method": "web_save",
                        "args": [
                            [],
                            {
                                "name": "Contact123",
                            },
                            {},
                        ],
                        "kwargs": {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        result = data["result"]
        contact_id = result[0]["id"]

        contact = self.env["res.partner"].browse(contact_id)
        self.assertEqual(contact.name, "Contact123")
        self.assertEqual(contact.create_uid, self.admin_user)

    def test_04_write_uid(self):
        """Check the write_uid of records created
        during an impersonated session"""
        # Login as admin
        self.authenticate(user="admin", password="admin")

        # Create a contact
        contact = self.env["res.partner"].create({"name": "ContactABC"})

        # Impersonate demo user and modify a contact
        self._impersonate_user(self.demo_user)

        response = self.url_open(
            "/web/dataset/call_kw/res.partner/web_save",
            data=json.dumps(
                {
                    "params": {
                        "model": "res.partner",
                        "method": "web_save",
                        "args": [
                            [contact.id],
                            {
                                "ref": "abc",
                            },
                            {},
                        ],
                        "kwargs": {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        result = data["result"]
        contact_id = result[0]["id"]

        self.assertEqual(contact.id, contact_id)
        self.assertEqual(contact.ref, "abc")
        self.assertEqual(contact.write_uid, self.admin_user)

    def test_05_create_uid_on_transient_model(self):
        """Check the create_uid of records created
        during an impersonated session on a transient model"""
        # Login as admin
        self.authenticate(user="admin", password="admin")

        # Impersonate demo user and create a wizard record
        self._impersonate_user(self.demo_user)

        response = self.url_open(
            "/web/dataset/call_kw/mail.followers.edit/web_save",
            data=json.dumps(
                {
                    "params": {
                        "model": "mail.followers.edit",
                        "method": "web_save",
                        "args": [
                            [],
                            {
                                "res_model": "res.partner",
                                "message": "Hello",
                            },
                            {},
                        ],
                        "kwargs": {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        result = data["result"]
        settings_id = result[0]["id"]

        wizard = self.env["mail.followers.edit"].browse(settings_id)
        self.assertIn("Hello", wizard.message)
        self.assertEqual(wizard.create_uid, self.demo_user)

    def test_06_limit_access_to_admin(self):
        """
        Test restriction on impersonating admin users
        with 'Administration: Settings' access rights.
        """
        config_settings = self.env["res.config.settings"].create(
            {"restrict_impersonate_admin_settings": True}
        )
        config_settings.execute()

        config_restrict = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("impersonate_login.restrict_impersonate_admin_settings")
        )
        self.assertTrue(config_restrict)

        admin_settings_group = self.env.ref("base.group_system")
        self.admin_user.group_ids += admin_settings_group

        self.authenticate(user=self.demo_login, password=self.demo_password)
        self.assertEqual(self.session.uid, self.demo_user.id)

        self.demo_user.group_ids += self.env.ref(
            "impersonate_login.group_impersonate_login"
        )

        with mute_logger("odoo.http"):
            data = self._impersonate_user(self.admin_user)
        self.assertEqual(
            data["error"]["data"]["message"],
            "You cannot impersonate users with "
            "'Administration: Settings' access rights.",
        )

    def _call_kw(self, model, method, args, kwargs=None):
        response = self.url_open(
            f"/web/dataset/call_kw/{model}/{method}",
            data=json.dumps(
                {
                    "params": {
                        "model": model,
                        "method": method,
                        "args": args,
                        "kwargs": kwargs or {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_07_attachment_without_record(self):
        """An attachment linked to no record stays readable by its creator
        during an impersonated session"""
        self.authenticate(user="admin", password="admin")
        self._impersonate_user(self.demo_user)

        # Like a report rendered before composing an email: no res_model,
        # so read access relies on the creator of the attachment.
        data = self._call_kw(
            "ir.attachment",
            "create",
            [[{"name": "report.txt", "datas": "aGVsbG8=", "res_model": False}]],
        )
        self.assertNotIn("error", data)
        attachment_id = data["result"][0]
        attachment = self.env["ir.attachment"].browse(attachment_id)
        self.assertEqual(attachment.create_uid, self.demo_user)

        data = self._call_kw("ir.attachment", "read", [[attachment_id], ["name"]])
        self.assertNotIn("error", data)
        self.assertEqual(data["result"][0]["name"], "report.txt")

    def test_08_back_to_origin_without_access_to_impersonator(self):
        """Going back works when the impersonated user cannot read the
        partner of the impersonating user"""
        admin_partner = self.admin_user.partner_id
        self.env["ir.rule"].create(
            {
                "name": "Hide the admin partner from other users",
                "model_id": self.env.ref("base.model_res_partner").id,
                "domain_force": (
                    f"['|', ('id', '!=', {admin_partner.id}),"
                    " ('id', '=', user.partner_id.id)]"
                ),
            }
        )
        self.assertFalse(
            self.env["res.partner"]
            .with_user(self.demo_user)
            .search([("id", "=", admin_partner.id)])
        )

        self.authenticate(user="admin", password="admin")
        self._impersonate_user(self.demo_user)
        data = self._get_session_info()
        self.assertEqual(data["result"]["uid"], self.demo_user.id)

        data = self._impersonate_user(self.admin_user)
        self.assertNotIn("error", data)
        self.assertEqual(data["result"]["tag"], "reload")

        data = self._get_session_info()
        self.assertEqual(data["result"]["uid"], self.admin_user.id)
        self.assertFalse(data["result"]["impersonate_from_uid"])
        log = self.env["impersonate.log"].search([], order="id desc", limit=1)
        self.assertTrue(log.date_end)
