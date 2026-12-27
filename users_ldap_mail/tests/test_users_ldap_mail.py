# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from unittest.mock import patch

from odoo.tests import Form, tagged

from odoo.addons.base.tests.common import BaseCommon

LOGGER = "odoo.addons.users_ldap_mail.models.users_ldap_model"


@tagged("post_install", "-at_install")
class TestUsersLdapMail(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ldap = cls.env["res.company.ldap"].create(
            {
                "company": cls.env.company.id,
                "ldap_base": "dc=example,dc=com",
                "ldap_filter": "(uid=%s)",
            }
        )

    def _get_conf(self):
        return next(
            conf
            for conf in self.env["res.company.ldap"]._get_ldap_dicts()
            if conf["id"] == self.ldap.id
        )

    def _get_entry(self, **attributes):
        # python-ldap returns every attribute value as a list of bytes
        values = {key: [value.encode()] for key, value in attributes.items()}
        return ("uid=jdoe,dc=example,dc=com", values)

    def _map(self, entry):
        return self.env["res.company.ldap"]._map_ldap_attributes(
            self._get_conf(), "jdoe", entry
        )

    def test_conf_contains_attribute_settings(self):
        conf = self._get_conf()
        self.assertEqual(conf["name_attribute"], "cn")
        self.assertEqual(conf["mail_attribute"], "mail")

    def test_default_attributes(self):
        values = self._map(self._get_entry(cn="José Doe", mail="jose@example.com"))
        self.assertEqual(values["name"], "José Doe")
        self.assertEqual(values["email"], "jose@example.com")

    def test_custom_attributes(self):
        self.ldap.write(
            {"name_attribute": "displayName", "mail_attribute": "otherMail"}
        )
        values = self._map(
            self._get_entry(
                cn="jdoe", displayName="John Doe", otherMail="john@example.com"
            )
        )
        self.assertEqual(values["name"], "John Doe")
        self.assertEqual(values["email"], "john@example.com")

    def test_missing_attribute(self):
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            values = self._map(self._get_entry(cn="John Doe"))
        self.assertEqual(values["name"], "John Doe")
        self.assertNotIn("email", values)
        self.assertIn('No LDAP attribute "mail"', logs.output[0])

    def test_empty_settings(self):
        self.ldap.write({"name_attribute": False, "mail_attribute": False})
        values = self._map(self._get_entry(cn="John Doe", mail="john@example.com"))
        # the value set by auth_ldap is kept untouched
        self.assertEqual(values["name"], b"John Doe")
        self.assertNotIn("email", values)

    def test_user_creation(self):
        entry = self._get_entry(cn="John Doe", mail="john@example.com")
        user_id = self.env["res.company.ldap"]._get_or_create_user(
            self._get_conf(), "ldap_mail_jdoe", entry
        )
        user = self.env["res.users"].browse(user_id)
        self.assertEqual(user.name, "John Doe")
        self.assertEqual(user.email, "john@example.com")

    def test_authentication(self):
        entry = self._get_entry(cn="John Doe", mail="john@example.com")
        ldap_class = type(self.env["res.company.ldap"])
        with patch.object(ldap_class, "_authenticate", return_value=entry):
            auth_info = self.env["res.users"]._login(
                {"login": "ldap_mail_login", "password": "x", "type": "password"},
                {"interactive": False},
            )
        user = self.env["res.users"].browse(auth_info["uid"])
        self.assertEqual(user.email, "john@example.com")

    def test_form_view(self):
        with Form(self.ldap) as form:
            form.name_attribute = "displayName"
            form.mail_attribute = "otherMail"
        self.assertEqual(self.ldap.name_attribute, "displayName")
        self.assertEqual(self.ldap.mail_attribute, "otherMail")
