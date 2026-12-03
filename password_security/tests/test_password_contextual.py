# Copyright 2026 Trobz (<https://trobz.com>)
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

from contextlib import contextmanager

from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user

from ..models import password_guess

LOGIN_MSG = "based on the user's login or email"
NAME_MSG = "based on the user's name"
PHONE_MSG = "based on the user's phone number"
COMPANY_MSG = "based on the user's company name"
DATABASE_MSG = "based on the database name"
COMMON_MSG = "it is a common password or a variant of one"

STRONG = "Kx9!mQ2#vL7z"


class AssertRaisesMessageMixin:
    @contextmanager
    def assertRaisesMessage(self, exception, message):
        """``assertRaises`` rolls back to a savepoint, ``assertRaisesRegex``
        does not"""
        with self.assertRaises(exception) as context:
            yield context
        self.assertIn(message, str(context.exception))


class TestPasswordContextual(AssertRaisesMessageMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_param("password_security.contextual", True)
        cls.acme = cls.env["res.company"].create({"name": "Acme Corp"})
        cls.user = new_test_user(
            cls.env,
            login="jdoe@trobz.com",
            name="John Doe",
            email="jdoe@trobz.com",
            password=STRONG,
            company_id=cls.acme.id,
            company_ids=[(6, 0, cls.acme.ids)],
        )
        cls.user.partner_id.write(
            {
                "phone": "+84 912 345 678",
                "country_id": cls.env.ref("base.vn").id,
            }
        )

    def assertRejected(self, password, message, user=None):
        with self.assertRaisesMessage(ValidationError, message):
            (user or self.user)._check_password_contextual(password)

    def assertAccepted(self, password, user=None):
        self.assertTrue((user or self.user)._check_password_contextual(password))

    def test_r1_exact(self):
        self.assertRejected("jdoe", LOGIN_MSG)
        self.assertRejected("ACME-CORP", COMPANY_MSG)
        self.assertRejected("John Doe", NAME_MSG)
        self.assertAccepted("jdoex-garden-party")

    def test_r2_short_tail(self):
        self.assertRejected("jdoe2024!", LOGIN_MSG)
        self.assertRejected("2026acme", COMPANY_MSG)
        self.assertRejected("acmecorp#", COMPANY_MSG)
        self.assertAccepted("correct-horse-battery-acme")

    def test_r2_boundary(self):
        self.assertRejected("AcmeJD", COMPANY_MSG)
        self.assertAccepted("acmehcm")

    def test_r2_counts_original_letters_only(self):
        self.assertRejected("Acm3C0rp!!", COMPANY_MSG)
        self.assertRejected("jd0e2010", LOGIN_MSG)

    def test_r2_max_extra_letters_param(self):
        self.params.set_param("password_security.max_extra_letters", 3)
        self.assertRejected("acmehcm", COMPANY_MSG)
        self.params.set_param("password_security.max_extra_letters", 1)
        self.assertAccepted("AcmeJD")

    def test_min_token_length_param(self):
        self.assertRejected("John2026!", NAME_MSG)
        self.params.set_param("password_security.min_token_length", 5)
        self.assertAccepted("John2026!")
        self.assertRejected("Acmecorp2026!", COMPANY_MSG)

    def test_invalid_param_falls_back_to_default(self):
        self.params.set_param("password_security.max_extra_letters", "two")
        with self.assertLogs(
            "odoo.addons.password_security.models.res_users", "WARNING"
        ):
            self.assertRejected("AcmeJD", COMPANY_MSG)
            self.assertAccepted("acmehcm")

    def test_short_login(self):
        """Login and email local part are checked below min_token_length"""
        user = new_test_user(
            self.env,
            login="bob",
            name="Robert Smith",
            email="bob@example.com",
            password=STRONG,
            company_id=self.acme.id,
            company_ids=[(6, 0, self.acme.ids)],
        )
        self.assertRejected("Bob2026!x", LOGIN_MSG, user=user)
        user.login = "rsmith"
        self.assertRejected("Bob2026!x", LOGIN_MSG, user=user)
        self.params.set_param("password_security.min_login_token_length", 4)
        self.assertAccepted("Bob2026!x", user=user)

    def test_r3_company_anywhere(self):
        self.assertRejected("iloveacmecorp2026", COMPANY_MSG)
        # A single word of a multi-word company name is not searched anywhere
        self.assertAccepted("my-acme-garden-party")

    def test_r3_min_substring_length_param(self):
        self.params.set_param("password_security.min_substring_length", 9)
        self.assertAccepted("iloveacmecorp2026")

    def test_r3_reports_token_category(self):
        """A company name also used as the user's name reports the name"""
        self.user.name = "Acme Corp"
        self.assertRejected("iloveacmecorp2026", NAME_MSG)

    def test_r3_single_word_company(self):
        company = self.env["res.company"].create({"name": "Trobz"})
        self.user.company_ids = [(4, company.id)]
        self.assertRejected("ilovetrobz2026", COMPANY_MSG)

    def test_r4_compounds(self):
        self.assertRejected("jdoeacme", LOGIN_MSG)
        self.assertAccepted("jdoe-sunflower")

    def test_r4_across_checks(self):
        # Only contextual ON: common entries are not pieces
        self.assertAccepted("acmeadmin")
        self.assertAccepted("Admin2026!")
        self.params.set_param("password_security.common", True)
        self.assertRejected("acmeadmin", COMPANY_MSG)
        self.assertRejected("Admin-Acme", COMMON_MSG)

    def test_leet_accents_case(self):
        self.assertRejected("Jd0e!", LOGIN_MSG)
        self.assertRejected("JD0E2024", LOGIN_MSG)
        self.assertRejected("Âcmé2024", COMPANY_MSG)

    def test_generic_company_word(self):
        company = self.env["res.company"].create({"name": "Acme Group"})
        self.user.company_ids = [(4, company.id)]
        self.assertRejected("Group2024!", COMPANY_MSG)
        self.assertAccepted("my-garden-group-of-friends")

    def test_commercial_company_name(self):
        customer = self.env["res.partner"].create(
            {"name": "Globex Industries", "is_company": True}
        )
        self.user.partner_id.parent_id = customer
        self.assertRejected("Globex2026!", COMPANY_MSG)
        self.assertRejected("myglobexindustries", COMPANY_MSG)

    def test_phone(self):
        self.assertRejected("84912345678", PHONE_MSG)
        self.assertRejected("Zz912345678!", PHONE_MSG)
        if "mobile" in self.user.partner_id._fields:
            self.user.partner_id.mobile = "0987 654 321"
            self.assertRejected("0987654321!", PHONE_MSG)

    def test_token_collision(self):
        """trobz comes from the email domain and the company: company wins"""
        company = self.env["res.company"].create({"name": "Trobz"})
        self.user.company_ids = [(4, company.id)]
        self.assertRejected("Trobz2025!", COMPANY_MSG)

    def test_login_email_and_database(self):
        self.assertRejected("jdoe@trobz.com", LOGIN_MSG)
        self.assertRejected("Trobz2025!", LOGIN_MSG)
        dbname = self.env.cr.dbname
        if len(password_guess.normalize(dbname)) >= password_guess.MIN_TOKEN_LENGTH:
            self.assertRejected(dbname + "2026!", DATABASE_MSG)

    def test_short_name_parts_ignored(self):
        user = new_test_user(
            self.env,
            login="wx",
            name="Vu Le",
            password=STRONG,
            company_id=self.acme.id,
            company_ids=[(6, 0, self.acme.ids)],
        )
        self.assertAccepted("Vu2026!", user=user)
        self.assertAccepted("Le2026!", user=user)

    def test_long_tokens_not_truncated(self):
        login = "averyveryverylongloginthatkeepsgoing@example.com"
        user = new_test_user(
            self.env,
            login=login,
            name="Long Login",
            password=STRONG,
            company_id=self.acme.id,
            company_ids=[(6, 0, self.acme.ids)],
        )
        self.assertRejected(login, LOGIN_MSG, user=user)
        self.assertAccepted("averyveryverylongloginthatkeepsgoingelsewhere", user=user)

    def test_write_checks_new_login(self):
        with self.assertRaisesMessage(ValidationError, LOGIN_MSG):
            self.user.write({"login": "newlogin", "password": "Newlogin2024!"})
        self.assertEqual(self.user.login, "jdoe@trobz.com")

    def test_admin_resets_other_user(self):
        """Checked against the target user's data, not the admin's"""
        admin = self.env.ref("base.user_admin")
        target = self.user.with_user(admin)
        with self.assertRaisesMessage(ValidationError, NAME_MSG):
            target.write({"password": "Johndoe85!"})
        target.write({"password": "Mitchell1985!"})

    def test_create_with_password(self):
        with self.assertRaisesMessage(ValidationError, NAME_MSG):
            new_test_user(
                self.env,
                login="msmith",
                name="Margaret Smith",
                password="Margaret1985!",
            )
        self.assertFalse(self.env["res.users"].search([("login", "=", "msmith")]))

    def test_change_password(self):
        with self.assertRaisesMessage(ValidationError, NAME_MSG):
            self.user.with_user(self.user).change_password(STRONG, "Johndoe85!")

    def test_public_user(self):
        """Contextual checks apply when an admin sets the public user's
        password: no exemption for the public user"""
        with self.assertRaisesMessage(ValidationError, "too easy to guess"):
            self.env.ref("base.public_user").write({"password": "Public2026!"})

    def test_full_policy_rejects(self):
        with self.assertRaisesMessage(ValidationError, COMPANY_MSG):
            self.user.write({"password": "Acme2026!"})
        self.user.write({"password": "Tq4#Brn!8wLx"})


class TestPasswordGuessableBatch(AssertRaisesMessageMixin, TransactionCase):
    """Each password is checked against its own user's context and history"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_param("password_security.contextual", True)
        params.set_param("password_security.common", True)

    def _vals(self, login, password):
        return {"login": login, "name": login.title(), "password": password}

    def test_batch_create_distinct_passwords(self):
        # Each password is derived from the *other* user's login
        users = self.env["res.users"].create(
            [
                self._vals("alphauser", "Bravouser2024!"),
                self._vals("bravouser", "Alphauser2024!"),
            ]
        )
        self.assertEqual(len(users), 2)
        for user in users:
            self.assertEqual(len(user.password_history_ids), 1)

    def test_batch_create_duplicate_passwords(self):
        users = self.env["res.users"].create(
            [self._vals("alphauser", STRONG), self._vals("bravouser", STRONG)]
        )
        self.assertEqual(len(users), 2)

    def test_batch_create_rollback(self):
        # bravouser is both the login and the name: the name message wins
        with self.assertRaisesMessage(ValidationError, NAME_MSG):
            self.env["res.users"].create(
                [
                    self._vals("alphauser", STRONG),
                    self._vals("bravouser", "Bravouser2024!"),
                ]
            )
        self.assertFalse(
            self.env["res.users"].search([("login", "in", ["alphauser", "bravouser"])])
        )

    def test_batch_write_shared_password(self):
        users = self.env["res.users"].create(
            [
                self._vals("alphauser", STRONG),
                self._vals("bravouser", "Tq4#Brn!8wLx"),
            ]
        )
        alpha, bravo = users
        # Allowed for alpha, derived from bravo's login: rejected for the batch
        with self.assertRaisesMessage(ValidationError, NAME_MSG):
            users.write({"password": "Bravouser2024!"})
        self.assertEqual(len(alpha.password_history_ids), 1)
        self.assertEqual(len(bravo.password_history_ids), 1)
        users.write({"password": "Sunflower#8274"})
        self.assertEqual(len(alpha.password_history_ids), 2)
        self.assertEqual(len(bravo.password_history_ids), 2)

    def test_batch_write_history_per_user(self):
        alpha, bravo = self.env["res.users"].create(
            [
                self._vals("alphauser", STRONG),
                self._vals("bravouser", "Tq4#Brn!8wLx"),
            ]
        )
        # STRONG is in alpha's history only: rejected for the batch...
        with self.assertRaisesMessage(UserError, "Cannot use the most recent"):
            (alpha | bravo).write({"password": STRONG})
        # ...but alpha's history does not reject bravo's password
        bravo.write({"password": STRONG})
        self.assertEqual(len(bravo.password_history_ids), 2)
