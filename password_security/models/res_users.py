# Copyright 2016 LasLabs Inc.
# Copyright 2017 Kaushal Prajapati <kbprajapati@live.com>.
# Copyright 2018 Modoolar <info@modoolar.com>.
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

import logging
import re
from datetime import datetime, timedelta

from odoo import api, fields, models, modules
from odoo.exceptions import UserError, ValidationError
from odoo.tools import config
from odoo.tools.misc import str2bool

from . import password_guess

_logger = logging.getLogger(__name__)


def delta_now(**kwargs):
    return datetime.now() + timedelta(**kwargs)


def _get_int_param(params, key, default):
    """Read an integer system parameter typed by hand: a missing or invalid
    value falls back to ``default`` instead of breaking every login."""
    value = params.get_param(key)
    try:
        return int(value) if value else default
    except ValueError:
        _logger.warning("Invalid value %r for %s, using %s", value, key, default)
        return default


class ResUsers(models.Model):
    _inherit = "res.users"

    password_write_date = fields.Datetime(
        "Last password update", default=fields.Datetime.now, readonly=True
    )
    password_history_ids = fields.One2many(
        comodel_name="res.users.pass.history",
        inverse_name="user_id",
        readonly=True,
    )

    def write(self, vals):
        if vals.get("password"):
            vals["password_write_date"] = fields.Datetime.now()
        return super().write(vals)

    @api.model
    def _get_all_password_params(self):
        params = self.env["ir.config_parameter"].sudo()
        res = {
            "minlength": int(
                params.get_param("auth_password_policy.minlength", default=0)
            ),
            "expiration_days": int(
                params.get_param("password_security.expiration_days", default=60)
            ),
            "minimum_hours": int(
                params.get_param("password_security.minimum_hours", default=60)
            ),
            "history": int(params.get_param("password_security.history", default=30)),
            "lower": int(params.get_param("password_security.lower", default=1)),
            "upper": int(params.get_param("password_security.upper", default=1)),
            "numeric": int(params.get_param("password_security.numeric", default=1)),
            "special": int(params.get_param("password_security.special", default=1)),
            # Opt-in: a missing parameter means OFF
            "common": str2bool(
                params.get_param("password_security.common") or "", default=False
            ),
            "contextual": str2bool(
                params.get_param("password_security.contextual") or "", default=False
            ),
            # Thresholds of the common and contextual checks
            "max_extra_letters": _get_int_param(
                params,
                "password_security.max_extra_letters",
                password_guess.MAX_EXTRA_LETTERS,
            ),
            "min_token_length": _get_int_param(
                params,
                "password_security.min_token_length",
                password_guess.MIN_TOKEN_LENGTH,
            ),
            "min_login_token_length": _get_int_param(
                params,
                "password_security.min_login_token_length",
                password_guess.MIN_LOGIN_TOKEN_LENGTH,
            ),
            "min_substring_length": _get_int_param(
                params,
                "password_security.min_substring_length",
                password_guess.MIN_SUBSTRING_LENGTH,
            ),
        }
        return res

    @api.model
    def get_password_policy(self):
        data = super().get_password_policy()
        pwd_params = self._get_all_password_params()
        data.update(
            {
                "password_lower": pwd_params["lower"],
                "password_upper": pwd_params["upper"],
                "password_numeric": pwd_params["numeric"],
                "password_special": pwd_params["special"],
            }
        )
        return data

    def _check_password_policy(self, passwords):
        if (
            self._password_checks_skipped_in_tests()
            # Skip the check while loading data files, to avoid blocking installations
            or self.env.context.get("install_mode")
        ):
            return True
        result = super()._check_password_policy(passwords)

        for password in passwords:
            if not password:
                continue
            self._check_password(password)

        return result

    def password_match_message(self):
        self.ensure_one()
        message = []
        pwd_params = self._get_all_password_params()
        if pwd_params["lower"]:
            message.append(
                self.env._(
                    "\n* Lowercase letter (at least %s characters)",
                    pwd_params["lower"],
                )
            )
        if pwd_params["upper"]:
            message.append(
                self.env._(
                    "\n* Uppercase letter (at least %s characters)",
                    pwd_params["upper"],
                )
            )
        if pwd_params["numeric"]:
            message.append(
                self.env._(
                    "\n* Numeric digit (at least %s characters)",
                    pwd_params["numeric"],
                )
            )
        if pwd_params["special"]:
            message.append(
                self.env._(
                    "\n* Special character (at least %s characters)",
                    pwd_params["special"],
                )
            )
        if message:
            message = [self.env._("Must contain the following:")] + message

        if pwd_params["minlength"]:
            message = [
                self.env._(
                    "Password must be %d characters or more.",
                    pwd_params["minlength"],
                )
            ] + message
        return "\r".join(message)

    def _set_password(self):
        # auth_password_policy checks ``self.mapped("password")`` against the
        # whole recordset, which loses the link between a password and its
        # user. Set each user's password on its own, so that the contextual
        # and history checks only see that user's password.
        res = None
        for user in self:
            res = super(ResUsers, user)._set_password()
        return res

    def _check_password(self, password):
        self._check_password_rules(password)
        self._check_password_common(password)
        self._check_password_contextual(password)
        self._check_password_history(password)
        return True

    @api.model
    def _password_checks_skipped_in_tests(self):
        return (
            config["test_enable"]
            and getattr(modules.module.current_test, "test_module", None)
            != "password_security"
        )

    @api.model
    def _get_password_common_list(self):
        """Return the raw common passwords: the built-in list and the entries
        set in the settings. Override to plug a bigger list in."""
        extra = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("password_security.common_extra", default="")
        )
        return list(password_guess.COMMON_PASSWORDS) + [
            line.strip() for line in (extra or "").splitlines() if line.strip()
        ]

    @api.model
    def _get_password_common_tokens(self):
        return password_guess.build_tokens(
            (
                (entry, password_guess.COMMON, False)
                for entry in self._get_password_common_list()
            ),
            min_token_length=self._get_all_password_params()["min_token_length"],
        )

    def _get_password_context_sources(self):
        """Return the raw context tokens of the target user as
        ``(value, category, substring_allowed)`` tuples."""
        self.ensure_one()
        user = self.sudo()
        partner = user.partner_id
        sources = []
        # The login and the email local part may be shorter than other tokens
        login_min = self._get_all_password_params()["min_login_token_length"]

        def add_address(value, keep_full):
            value = (value or "").strip()
            if not value:
                return
            if keep_full or "@" not in value:
                sources.append((value, "login", False, login_min))
            if "@" in value:
                local, _sep, domain = value.rpartition("@")
                sources.append((local, "login", False, login_min))
                sources.append((domain.split(".")[0], "login", False))

        add_address(user.login, keep_full=True)
        add_address(user.email, keep_full=False)

        name = partner.name or ""
        sources.append((name, "name", False))
        sources.extend((word, "name", False) for word in name.split())

        phone_code = str(partner.country_id.phone_code or "")
        for field_name in ("phone", "mobile"):
            if field_name not in partner._fields:
                continue
            digits = re.sub(r"\D", "", partner[field_name] or "")
            if not digits:
                continue
            sources.append((digits, "phone", False))
            if phone_code and digits.startswith(phone_code):
                sources.append((digits[len(phone_code) :], "phone", False))

        company_names = user.company_ids.mapped("name") + [
            partner.commercial_company_name or ""
        ]
        for company_name in company_names:
            if not company_name:
                continue
            # The full name, spaces removed by normalization, can be found
            # anywhere in the password (R3); single words cannot.
            sources.append((company_name, "company", True))
            sources.extend((word, "company", False) for word in company_name.split())

        sources.append((self.env.cr.dbname, "database", False))
        return sources

    def _get_password_context_tokens(self):
        return password_guess.build_tokens(
            self._get_password_context_sources(),
            min_token_length=self._get_all_password_params()["min_token_length"],
        )

    def _password_guessable_message(self, category):
        messages = {
            "common": self.env._(
                "This password is too easy to guess: it is a common password "
                "or a variant of one."
            ),
            "login": self.env._(
                "This password is too easy to guess: it must not be based on "
                "the user's login or email."
            ),
            "name": self.env._(
                "This password is too easy to guess: it must not be based on "
                "the user's name."
            ),
            "phone": self.env._(
                "This password is too easy to guess: it must not be based on "
                "the user's phone number."
            ),
            "company": self.env._(
                "This password is too easy to guess: it must not be based on "
                "the user's company name."
            ),
            "database": self.env._(
                "This password is too easy to guess: it must not be based on "
                "the database name."
            ),
        }
        return messages[category]

    def _check_password_common(self, password):
        """Reject common passwords and their variants. Does not depend on
        the user, so it can run before the target user is known."""
        if not password or self._password_checks_skipped_in_tests():
            return True
        pwd_params = self._get_all_password_params()
        if not pwd_params["common"]:
            return True
        tokens = self._get_password_common_tokens()
        pieces = {token: category for token, (category, _sub) in tokens.items()}
        category = self._password_find_match(password, tokens, pieces, pwd_params)
        if category:
            raise ValidationError(self._password_guessable_message(category))
        return True

    def _check_password_contextual(self, password):
        """Reject passwords derived from the target user's own data."""
        self.ensure_one()
        if not password or self._password_checks_skipped_in_tests():
            return True
        pwd_params = self._get_all_password_params()
        if not pwd_params["contextual"]:
            return True
        tokens = self._get_password_context_tokens()
        pieces = {}
        if pwd_params["common"]:
            pieces.update(
                (token, category)
                for token, (
                    category,
                    _sub,
                ) in self._get_password_common_tokens().items()
            )
        pieces.update((token, category) for token, (category, _sub) in tokens.items())
        category = self._password_find_match(password, tokens, pieces, pwd_params)
        if category:
            raise ValidationError(self._password_guessable_message(category))
        return True

    @api.model
    def _password_find_match(self, password, tokens, pieces, pwd_params):
        return password_guess.find_match(
            password_guess.password_forms(password),
            tokens,
            pieces,
            max_extra_letters=pwd_params["max_extra_letters"],
            min_substring_length=pwd_params["min_substring_length"],
        )

    def _check_password_rules(self, password):
        self.ensure_one()
        if not password or self._password_checks_skipped_in_tests():
            return True
        pwd_params = self._get_all_password_params()
        password_regex = [
            "^",
            "(?=.*?[a-z]){" + str(pwd_params["lower"]) + ",}",
            "(?=.*?[A-Z]){" + str(pwd_params["upper"]) + ",}",
            "(?=.*?\\d){" + str(pwd_params["numeric"]) + ",}",
            r"(?=.*?[\W_]){" + str(pwd_params["special"]) + ",}",
            ".{" + str(pwd_params["minlength"]) + ",}$",
        ]
        if not re.search("".join(password_regex), password):
            raise ValidationError(self.password_match_message())

        return True

    def _password_has_expired(self):
        self.ensure_one()
        if not self.password_write_date:
            return True

        pwd_params = self._get_all_password_params()
        if not pwd_params["expiration_days"]:
            return False

        days = (fields.Datetime.now() - self.password_write_date).days
        return days > pwd_params["expiration_days"]

    def action_expire_password(self):
        for user in self:
            user.mapped("partner_id").signup_prepare(signup_type="reset")

    def _validate_pass_reset(self):
        """It provides validations before initiating a pass reset email
        :raises: UserError on invalidated pass reset attempt
        :return: True on allowed reset
        """
        pwd_params = self._get_all_password_params()
        for user in self:
            if pwd_params["minimum_hours"] <= 0:
                continue
            write_date = user.password_write_date
            delta = timedelta(hours=pwd_params["minimum_hours"])
            if write_date + delta > datetime.now():
                raise UserError(
                    self.env._(
                        "Passwords can only be reset every %d hour(s). "
                        "Please contact an administrator for assistance.",
                        pwd_params["minimum_hours"],
                    )
                )
        return True

    def _check_password_history(self, password):
        """It validates proposed password against existing history
        :raises: UserError on reused password
        """
        crypt = self._crypt_context()
        pwd_params = self._get_all_password_params()
        for user in self:
            if not pwd_params["history"]:  # disabled
                recent_passes = self.sudo().env["res.users.pass.history"]
            elif pwd_params["history"] < 0:  # unlimited
                recent_passes = user.sudo().password_history_ids
            else:
                recent_passes = user.sudo().password_history_ids[
                    : pwd_params["history"]
                ]
            if recent_passes.filtered(
                lambda r: crypt.verify(password, r.password_crypt)
            ):
                raise UserError(
                    self.env._(
                        "Cannot use the most recent %d passwords",
                        pwd_params["history"],
                    )
                )

    def _set_encrypted_password(self, uid, pw):
        """It saves password crypt history for history rules"""
        res = super()._set_encrypted_password(uid, pw)

        self.env["res.users.pass.history"].create(
            {
                "user_id": uid,
                "password_crypt": pw,
            }
        )
        return res

    @api.model
    def signup(self, values, token=None):
        # ``signup`` invalidates the token before it sets the password. Roll
        # back when the password is refused, so the same link can be reused.
        with self.env.cr.savepoint():
            return super().signup(values, token=token)

    def action_reset_password(self):
        """Disallow password resets inside of Minimum Hours"""
        if not self.env.context.get("install_mode") and not self.env.context.get(
            "create_user"
        ):
            if not self.env.user._is_admin():
                users = self.filtered(lambda user: user.active)
                users._validate_pass_reset()
        return super().action_reset_password()
