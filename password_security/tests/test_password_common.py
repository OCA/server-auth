# Copyright 2026 Trobz (<https://trobz.com>)
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

from contextlib import contextmanager

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, new_test_user

from ..models import password_guess

COMMON_MSG = "it is a common password or a variant of one"


class TestPasswordCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_param("password_security.common", True)
        cls.user = new_test_user(
            cls.env, login="zephyrine", name="Zephyrine", password="Kx9!mQ2#vL7z"
        )

    @contextmanager
    def assertRaisesMessage(self, exception, message):
        """``assertRaises`` rolls back to a savepoint, ``assertRaisesRegex``
        does not"""
        with self.assertRaises(exception) as context:
            yield context
        self.assertIn(message, str(context.exception))

    def assertRejected(self, password, message=COMMON_MSG):
        with self.assertRaisesMessage(ValidationError, message):
            self.user._check_password_common(password)

    def assertAccepted(self, password):
        self.assertTrue(self.user._check_password_common(password))

    def test_list_entries_rejected(self):
        for entry in password_guess.COMMON_PASSWORDS:
            with self.subTest(entry=entry):
                self.assertRejected(entry)

    def test_variants_rejected(self):
        for password in (
            "Admin2026!",
            "Odoo2027!",
            "Changeme2026!",
            "Welcome#",
            "Passw0rd!",
            "P@ssw0rd2025",
            "1234567",
            "QWERTY",
            "Portal!",
            "Mật khẩu",
        ):
            with self.subTest(password=password):
                self.assertRejected(password)

    def test_compounds_rejected(self):
        for password in ("odooadmin", "odoo2026welcome", "Admin-Odoo"):
            with self.subTest(password=password):
                self.assertRejected(password)

    def test_allowed(self):
        for password in ("testing-my-patience", "xK9#vT2qLm!pR", "Acme2026!"):
            with self.subTest(password=password):
                self.assertAccepted(password)

    def test_deliberate_coverage_limits(self):
        """Not broadened on purpose: these stay accepted by the common check"""
        for password in (
            "2026Admin2027!",
            "0d002026Welc0me!",
            "Qwertyuiop1!",
            "Summer2026!!",
        ):
            with self.subTest(password=password):
                self.assertAccepted(password)

    def test_list_override(self):
        users_class = type(self.env["res.users"])
        original = users_class._get_password_common_list

        def _get_password_common_list(self):
            return original(self) + ["zanzibar"]

        self.assertAccepted("Zanzibar2026!")
        users_class._get_password_common_list = _get_password_common_list
        try:
            self.assertRejected("Zanzibar2026!")
        finally:
            users_class._get_password_common_list = original

    def test_extra_entries(self):
        self.params.set_param(
            "password_security.common_extra", "ProjectX\n\n  ab1 \nAcme-Corp\n"
        )
        self.assertRejected("ProjectX2026!")
        self.assertRejected("acmecorp#")
        # Entries shorter than 4 chars are ignored
        self.assertAccepted("ab1")
        # Ignored while the check is OFF
        self.params.set_param("password_security.common", False)
        self.assertAccepted("ProjectX2026!")

    def test_settings_extra_entries(self):
        settings = self.env["res.config.settings"]
        settings.create(
            {"password_common": True, "password_common_extra": "ProjectX\n"}
        ).execute()
        self.assertEqual(
            self.params.get_param("password_security.common_extra"), "ProjectX"
        )
        self.assertEqual(settings.create({}).password_common_extra, "ProjectX")
        settings.create(
            {"password_common": True, "password_common_extra": ""}
        ).execute()
        self.assertFalse(self.params.get_param("password_security.common_extra"))

    def test_settings_unchecked_removes_parameter(self):
        settings = self.env["res.config.settings"]
        settings.create({"password_common": False}).execute()
        self.assertFalse(self.params.get_param("password_security.common"))
        self.assertFalse(self.env["res.users"]._get_all_password_params()["common"])
        self.assertAccepted("Admin2026!")

    def test_public_user(self):
        """The signup controller runs the common check on the public user"""
        with self.assertRaisesMessage(ValidationError, COMMON_MSG):
            self.env.ref("base.public_user")._check_password_common("Welcome2026!")

    def test_independence(self):
        """With only the common check ON, context data is not checked"""
        company = self.env["res.company"].create({"name": "Acme"})
        user = new_test_user(
            self.env,
            login="acmeworker",
            name="Worker",
            password="Kx9!mQ2#vL7z",
            company_id=company.id,
            company_ids=[(6, 0, company.ids)],
        )
        self.assertTrue(user._check_password("Acme2026!"))
        self.assertTrue(user._check_password("Acmeadmin2026!"))

    def test_full_policy(self):
        """Integration: complexity rules pass, the common check rejects"""
        with self.assertRaisesMessage(ValidationError, COMMON_MSG):
            self.user.write({"password": "Changeme2026!"})
        self.user.write({"password": "Tq4#Brn!8wLx"})

    def test_default_off(self):
        self.params.set_param("password_security.common", False)
        self.assertFalse(self.params.get_param("password_security.common"))
        self.assertFalse(self.params.get_param("password_security.contextual"))
        self.assertTrue(self.user._check_password("Admin2026!"))
        self.assertTrue(self.user._check_password("Zephyrine2026!"))
