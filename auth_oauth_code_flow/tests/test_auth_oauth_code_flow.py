# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import json
import logging
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from odoo.exceptions import AccessDenied
from odoo.tests.common import mute_logger

from ..utils import pkce_challenge
from .common import (
    BASE_URL,
    EMAILS_URL,
    MODULE_LOGGER,
    PROFILE,
    RES_USERS_LOGGER,
    SECRETS,
    TOKEN_URL,
    USER_URL,
    ListHandler,
    TestCodeFlowCommon,
    make_response,
)


class TestTokenExchange(TestCodeFlowCommon):
    def test_post_auth_sends_expected_request(self):
        params = self._begin(verifier="verifier-" + "x" * 40)
        http = self._http(emails=[])
        _db, _login, token = self._login(http, params)
        self.assertEqual(token, "gho_tok")
        (post,) = http.posts
        self.assertEqual(post["url"], TOKEN_URL)
        self.assertEqual(post["data"]["client_id"], "gh_client_id")
        self.assertEqual(post["data"]["client_secret"], "gh_client_secret")
        self.assertEqual(post["data"]["code"], "the_code")
        self.assertEqual(post["data"]["grant_type"], "authorization_code")
        self.assertEqual(post["data"]["redirect_uri"], BASE_URL + "auth_oauth/signin")
        self.assertEqual(post["data"]["code_verifier"], "verifier-" + "x" * 40)
        self.assertEqual(post["headers"]["Accept"], "application/json")
        self.assertIsNone(post["auth"])

    def test_basic_auth_keeps_secret_out_of_body(self):
        self.provider.token_endpoint_auth_method = "client_secret_basic"
        http = self._http(emails=[])
        self._login(http)
        (post,) = http.posts
        self.assertEqual(post["auth"], ("gh_client_id", "gh_client_secret"))
        self.assertNotIn("client_secret", post["data"])

    def test_public_client_sends_no_secret(self):
        self.provider.token_endpoint_auth_method = "none"
        http = self._http(emails=[])
        self._login(http)
        (post,) = http.posts
        self.assertIsNone(post["auth"])
        self.assertNotIn("client_secret", post["data"])
        self.assertEqual(post["data"]["client_id"], "gh_client_id")

    def test_pkce_disabled_sends_no_verifier(self):
        self.provider.use_pkce = False
        params = self._begin(verifier=None)
        http = self._http(emails=[])
        self._login(http, params)
        self.assertNotIn("code_verifier", http.posts[0]["data"])

    def test_urlencoded_token_response(self):
        token = make_response(
            raw=b"access_token=gho_form&scope=user%3Aemail&token_type=bearer",
            content_type="application/x-www-form-urlencoded; charset=utf-8",
        )
        http = self._http(token=token, emails=[])
        _db, _login, access_token = self._login(http)
        self.assertEqual(access_token, "gho_form")
        self.assertEqual(http.gets[0]["headers"]["Authorization"], "Bearer gho_form")

    def test_user_info_uses_bearer_header(self):
        http = self._http(emails=[])
        self._login(http)
        for call in http.gets:
            self.assertEqual(call["headers"]["Authorization"], "Bearer gho_tok")
            self.assertNotIn("params", call)

    def test_caller_supplied_access_token_is_ignored(self):
        params = dict(self._begin(), access_token="attacker-token")
        http = self._http(emails=[])
        _db, _login, token = self._login(http, params)
        self.assertEqual(token, "gho_tok")
        self.assertEqual(http.gets[0]["headers"]["Authorization"], "Bearer gho_tok")

    # -- failures -----------------------------------------------------
    def test_missing_code(self):
        params = self._begin()
        params.pop("code")
        http = self._http()
        with self._no_log_noise():
            self._assert_denied(http, params)
        self.assertEqual(http.posts, [])

    def test_unknown_state_nonce(self):
        params = self._params(self.provider, "never-issued")
        http = self._http()
        with self._no_log_noise():
            self._assert_denied(http, params)
        self.assertEqual(http.posts, [])

    def test_state_without_nonce_or_garbage(self):
        http = self._http()
        for state in ("{}", "not json", ""):
            with self._no_log_noise():
                self._assert_denied(http, {"code": "c", "state": state})
        self.assertEqual(http.posts, [])

    def test_nonce_is_single_use(self):
        params = self._begin()
        self._login(self._http(emails=[]), params)
        http = self._http(emails=[])
        with self._no_log_noise():
            self._assert_denied(http, params)
        self.assertEqual(http.posts, [])

    def test_nonce_bound_to_provider(self):
        other = self.provider.copy({"name": "Other"})
        params = self._begin(provider=other, nonce="n-other")
        http = self._http()
        with self._no_log_noise():
            self._assert_denied(http, params)
        self.assertEqual(http.posts, [])

    def test_pkce_enabled_but_verifier_missing(self):
        params = self._begin(verifier=None)
        http = self._http()
        with self._no_log_noise():
            self._assert_denied(http, params)
        self.assertEqual(http.posts, [])

    def test_oauth_error_with_http_200(self):
        """GitHub reports a bad/expired code with HTTP 200 and an error body."""
        for error in ("bad_verification_code", "expired_token"):
            http = self._http(token=make_response({"error": error}))
            with self._no_log_noise():
                self._assert_denied(http, self._begin(nonce="n-" + error))

    def test_http_error_from_token_endpoint(self):
        for status, body in ((400, {"error": "invalid_grant"}), (500, {})):
            http = self._http(token=make_response(body, status=status))
            with self._no_log_noise():
                self._assert_denied(http, self._begin(nonce=f"n-{status}"))

    def test_network_error_from_token_endpoint(self):
        http = self._http(token=requests.ConnectionError("boom"))
        with self._no_log_noise():
            self._assert_denied(http)

    def test_invalid_token_responses(self):
        bad = [
            make_response(raw=b"<html>oops</html>", content_type="text/html"),
            make_response(raw=b"{not json", content_type="application/json"),
            make_response([1, 2]),
            make_response({"token_type": "bearer"}),  # no access_token
            make_response({"access_token": ""}),
        ]
        for i, token in enumerate(bad):
            http = self._http(token=token)
            with self._no_log_noise():
                self._assert_denied(http, self._begin(nonce=f"n-bad-{i}"))

    def test_secrets_and_tokens_are_not_logged(self):
        """Nothing the module logs may contain credentials.

        Only the module's own logger is inspected: ``odoo.sql_db`` logs every
        INSERT at DEBUG level, including the ``oauth_access_token`` column
        that core stores on purpose, and is outside this module's control.
        Success and failure paths are both run, so that every log call of
        the module is reached with secrets in play.
        """
        logger = logging.getLogger(MODULE_LOGGER)
        handler = ListHandler()
        old_propagate = logger.propagate
        logger.propagate = False
        self.addCleanup(setattr, logger, "propagate", old_propagate)
        old_level = logger.level
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
        self.addCleanup(logger.setLevel, old_level)
        self.addCleanup(logger.removeHandler, handler)

        denied = [
            # OAuth error with HTTP 200 (GitHub style) and HTTP failure
            self._http(token=make_response({"error": "bad_verification_code"})),
            self._http(token=make_response({}, status=500)),
            # token exchange fine, user information refused
            self._http(profile=make_response({}, status=401)),
        ]
        for i, http in enumerate(denied):
            with mute_logger(MODULE_LOGGER), self.assertRaises(AccessDenied):
                self._login(http, self._begin(nonce=f"n-deny-{i}"))
        # success, with the email endpoint refusing (logs a warning)
        forbidden = make_response({"message": "forbidden"}, status=403)
        self._login(self._http(emails=forbidden), self._begin(nonce="n-ok"))

        self.assertTrue(handler.lines, "the module logged nothing: vacuous test")
        text = "\n".join(handler.lines)
        for secret in SECRETS:
            self.assertNotIn(secret, text)


class TestIdentity(TestCodeFlowCommon):
    def _ok_login(self, profile, emails=None):
        http = self._http(profile=profile, emails=emails)
        return self._login(http), http

    def test_public_email_from_profile(self):
        profile = dict(PROFILE, email="john@example.com")
        # emails endpoint must not even be needed
        (_db, login, _token), http = self._ok_login(profile, emails=None)
        self.assertEqual(login, "john@example.com")
        self.assertEqual([c["url"] for c in http.gets], [USER_URL])
        user = self.Users.search([("login", "=", login)])
        self.assertEqual(user.oauth_uid, "12345678")
        self.assertEqual(user.oauth_provider_id, self.provider)

    def test_private_primary_verified_email(self):
        emails = [
            {
                "email": "private@example.com",
                "primary": True,
                "verified": True,
                "visibility": "private",
            }
        ]
        (_db, login, _token), http = self._ok_login(PROFILE, emails)
        self.assertEqual(login, "private@example.com")
        self.assertEqual([c["url"] for c in http.gets], [USER_URL, EMAILS_URL])

    def test_multiple_emails_primary_verified_wins(self):
        emails = [
            {"email": "other@example.com", "primary": False, "verified": True},
            {"email": "unverified@example.com", "primary": False, "verified": False},
            {"email": "main@example.com", "primary": True, "verified": True},
        ]
        (_db, login, _token), _http = self._ok_login(PROFILE, emails)
        self.assertEqual(login, "main@example.com")

    def test_unverified_primary_is_never_used(self):
        emails = [
            {"email": "main@example.com", "primary": True, "verified": False},
            {"email": "second@example.com", "primary": False, "verified": True},
        ]
        (_db, login, _token), _http = self._ok_login(PROFILE, emails)
        self.assertEqual(login, "second@example.com")

    def _validate_with(self, emails, profile=None):
        if profile is None:
            profile = PROFILE.copy()
        http = self._http(profile=profile, emails=emails)
        with http.patched():
            return self.Users._auth_oauth_validate(self.provider.id, "gho_tok")

    def test_no_suitable_verified_email(self):
        validation = self._validate_with(
            [{"email": "a@example.com", "primary": True, "verified": False}]
        )
        self.assertNotIn("email", validation)

    def test_forbidden_missing_scope(self):
        forbidden = make_response({"message": "Not Found"}, status=403)
        with mute_logger(RES_USERS_LOGGER):
            validation = self._validate_with(forbidden)
        self.assertNotIn("email", validation)
        self.assertEqual(validation["user_id"], "12345678")

    def test_email_endpoint_unavailable(self):
        for answer in (
            requests.ConnectionError("down"),
            make_response({}, status=500),
            make_response(raw=b"garbage", content_type="text/plain"),
            make_response({"message": "no list"}),
        ):
            with mute_logger(RES_USERS_LOGGER):
                validation = self._validate_with(answer)
            self.assertNotIn("email", validation)

    def test_empty_email_list(self):
        self.assertNotIn("email", self._validate_with([]))

    def test_no_email_anywhere_username_fallback(self):
        http = self._http(emails=[])
        with http.patched():
            validation = self.Users._auth_oauth_validate(self.provider.id, "t")
            self.assertNotIn("email", validation)
            values = self.Users._generate_signup_values(
                self.provider.id, validation, {"access_token": "t"}
            )
        self.assertEqual(values["login"], "john-doe")
        self.assertNotIn("email", values)
        self.assertEqual(values["name"], "John Doe")

    def test_no_email_endpoint_configured(self):
        self.provider.email_endpoint = False
        http = self._http(emails=None)
        with http.patched():
            validation = self.Users._auth_oauth_validate(self.provider.id, "t")
        self.assertNotIn("email", validation)
        self.assertEqual([c["url"] for c in http.gets], [USER_URL])

    def test_signup_values_use_real_email_when_present(self):
        values = self.Users._generate_signup_values(
            self.provider.id,
            {"user_id": "1", "login": "john-doe", "email": "a@example.com"},
            {"access_token": "t"},
        )
        self.assertEqual(values["login"], "a@example.com")
        self.assertEqual(values["email"], "a@example.com")

    def test_token_map_is_applied(self):
        self.provider.code_flow_token_map = "uid:user_id handle:login"
        validation = self._validate_with([], profile={"uid": "u-1", "handle": "johnny"})
        self.assertEqual(validation["user_id"], "u-1")
        self.assertEqual(validation["login"], "johnny")

    # -- invalid user information -------------------------------------
    def test_invalid_user_information(self):
        cases = [
            make_response({}, status=401),
            make_response(raw=b"nope", content_type="text/plain"),
            make_response(["not", "a", "dict"]),
            make_response({"error": "bad_credentials"}),
            make_response({"login": "john-doe"}),  # no user id
            requests.ConnectionError("down"),
        ]
        for i, profile in enumerate(cases):
            http = self._http(profile=profile, emails=[])
            with self._no_log_noise():
                self._assert_denied(http, self._begin(nonce=f"n-ui-{i}"))

    def test_failed_login_creates_no_user(self):
        before = self.Users.with_context(active_test=False).search_count([])
        http = self._http(profile={"login": "ghost"})
        with self._no_log_noise(), self.assertRaises(AccessDenied):
            self._login(http)
        self.assertEqual(
            self.Users.with_context(active_test=False).search_count([]), before
        )

    # -- PKCE ---------------------------------------------------------
    def test_verifier_matches_challenge_of_same_transaction(self):
        from ..controllers.main import OAuthCodeFlowLogin

        core_state = json.dumps({"d": "db", "p": self.provider.id, "r": "web"})
        links = {}

        def core_providers():
            return [
                {
                    "id": self.provider.id,
                    "use_code_flow": True,
                    "use_pkce": True,
                    "auth_endpoint": self.provider.auth_endpoint,
                    "auth_link": self.provider.auth_endpoint
                    + "?"
                    + urlencode(
                        {
                            "response_type": "token",
                            "client_id": "gh_client_id",
                            "redirect_uri": BASE_URL + "auth_oauth/signin",
                            "scope": "read:user user:email",
                            "state": core_state,
                        }
                    ),
                }
            ]

        ctrl_request = Mock()
        ctrl_request.session = self.session
        with (
            patch(
                "odoo.addons.auth_oauth.controllers.main.OAuthLogin.list_providers",
                side_effect=lambda *a, **k: core_providers(),
            ),
            patch(
                "odoo.addons.auth_oauth_code_flow.controllers.main.request",
                ctrl_request,
            ),
        ):
            # two independent login-page renders (two concurrent attempts)
            for name in ("first", "second"):
                (provider,) = OAuthCodeFlowLogin().list_providers()
                links[name] = parse_qs(urlsplit(provider["auth_link"]).query)

        for query in links.values():
            self.assertEqual(query["response_type"], ["code"])
            self.assertEqual(query["client_id"], ["gh_client_id"])
            self.assertEqual(query["scope"], ["read:user user:email"])
            self.assertEqual(query["redirect_uri"], [BASE_URL + "auth_oauth/signin"])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            state = json.loads(query["state"][0])
            self.assertEqual(state["p"], self.provider.id)
            self.assertTrue(state["n"])
        self.assertNotEqual(
            links["first"]["code_challenge"], links["second"]["code_challenge"]
        )

        # complete the *second* attempt first, then the first one
        for name in ("second", "first"):
            query = links[name]
            params = {"code": "c-" + name, "state": query["state"][0]}
            http = self._http(emails=[])
            with http.patched():
                self.Users.auth_oauth(self.provider.id, params)
            sent_verifier = http.posts[0]["data"]["code_verifier"]
            self.assertEqual(pkce_challenge(sent_verifier), query["code_challenge"][0])


class TestOtherProvidersUnaffected(TestCodeFlowCommon):
    def test_module_does_not_create_global_config_parameters(self):
        data = self.env["ir.model.data"].search(
            [
                ("module", "=", "auth_oauth_code_flow"),
                ("model", "=", "ir.config_parameter"),
            ]
        )
        self.assertFalse(data)

    def test_standard_provider_keeps_core_validation(self):
        std = self.env["auth.oauth.provider"].create(
            {
                "name": "Plain OAuth2",
                "client_id": "c",
                "auth_endpoint": "https://idp.example/auth",
                "validation_endpoint": "https://idp.example/userinfo",
                "body": "Plain",
                "enabled": True,
            }
        )
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_bool("auth_oauth.authorization_header", False)
        seen = {}

        def fake_get(url, **kwargs):
            seen.update(kwargs)
            return make_response({"user_id": "7", "email": "p@example.com"})

        with patch("requests.get", side_effect=fake_get):
            self.Users._auth_oauth_validate(std.id, "tok")
        # query-string token, no Authorization header: unchanged core behaviour
        self.assertEqual(seen.get("params"), {"access_token": "tok"})
        self.assertNotIn("Authorization", seen.get("headers") or {})
        # and the global parameter was not touched by this module
        self.assertFalse(icp.get_bool("auth_oauth.authorization_header"))


class TestSignupPersistence(TestCodeFlowCommon):
    """What ends up in res.users / res.partner, through the real signup()."""

    def _values(self, validation, provider=None):
        provider = provider or self.provider
        validation = dict({"user_id": "99", "login": "john-doe"}, **validation)
        return self.Users._generate_signup_values(
            provider.id, validation, {"access_token": "t"}
        )

    def _token_for(self, partner):
        # signup tokens are signed payloads, not stored fields
        partner.signup_prepare()
        return partner._generate_signup_token()

    def test_new_user_without_email_has_no_email_persisted(self):
        values = self._values({"name": "John Doe"})
        login, _pw = self.Users.signup(values)
        self.assertEqual(login, "john-doe")
        user = self.Users.search([("login", "=", "john-doe")])
        self.assertEqual(user.oauth_uid, "99")
        self.assertFalse(user.email)
        self.assertFalse(user.partner_id.email)

    def test_full_login_without_email_persists_no_email(self):
        http = self._http(emails=[])
        _db, login, _token = self._login(http)
        self.assertEqual(login, "john-doe")
        user = self.Users.search([("login", "=", "john-doe")])
        self.assertEqual(user.oauth_uid, "12345678")
        self.assertFalse(user.email)
        self.assertFalse(user.partner_id.email)

    def test_full_login_with_private_email_persists_it(self):
        emails = [{"email": "p@example.com", "primary": True, "verified": True}]
        http = self._http(emails=emails)
        _db, _login, _token = self._login(http)
        user = self.Users.search([("oauth_uid", "=", "12345678")])
        self.assertEqual(user.login, "p@example.com")
        self.assertEqual(user.email, "p@example.com")
        self.assertEqual(user.partner_id.email, "p@example.com")

    def test_real_email_is_never_replaced(self):
        values = self._values({"email": "real@example.com"})
        self.Users.signup(values)
        user = self.Users.search([("oauth_uid", "=", "99")])
        self.assertEqual(user.email, "real@example.com")
        self.assertEqual(user.partner_id.email, "real@example.com")

    def test_invited_partner_without_user_keeps_invited_email(self):
        partner = self.env["res.partner"].create(
            {"name": "Invited", "email": "invited@example.com"}
        )
        token = self._token_for(partner)
        values = self._values({"name": "John Doe"})
        self.assertNotIn("email", values)
        self.Users.signup(values, token)
        user = self.Users.search([("login", "=", "john-doe")])
        self.assertEqual(user.partner_id, partner)
        self.assertEqual(user.email, "invited@example.com")
        self.assertEqual(partner.email, "invited@example.com")

    def test_invited_existing_user_keeps_login_and_email(self):
        user = self.Users.create(
            {"name": "Inv", "login": "inv-user", "email": "inv@example.com"}
        )
        token = self._token_for(user.partner_id)
        values = self._values({"name": "John Doe"})
        self.Users.signup(values, token)
        user.invalidate_recordset()
        self.assertEqual(user.login, "inv-user")
        self.assertEqual(user.email, "inv@example.com")
        self.assertEqual(user.partner_id.email, "inv@example.com")
        self.assertEqual(user.oauth_uid, "99")

    def test_other_providers_keep_core_signup_behaviour(self):
        std = self.env["auth.oauth.provider"].create(
            {
                "name": "Plain",
                "client_id": "c",
                "auth_endpoint": "https://idp.example/auth",
                "validation_endpoint": "https://idp.example/userinfo",
                "body": "Plain",
            }
        )
        values = self._values({"login": "plain-user"}, provider=std)
        self.Users.signup(values)
        # core ignores the profile "login" and uses its own placeholder; the
        # signup of a non-code-flow provider must be left exactly as it was
        user = self.Users.search(
            [("oauth_uid", "=", "99"), ("oauth_provider_id", "=", std.id)]
        )
        self.assertEqual(len(user), 1)
        self.assertEqual(user.login, f"provider_{std.id}_user_99")
        self.assertEqual(user.email, user.login)


class TestGithubDataRecord(TestCodeFlowCommon):
    def test_installed_github_provider(self):
        github = self.env.ref("auth_oauth_code_flow.provider_github")
        self.assertTrue(github.use_code_flow)
        # ``enabled`` is deliberately not asserted: the record is noupdate and
        # an administrator may have enabled it in this database.
        self.assertTrue(github.use_pkce)
        self.assertEqual(github.token_endpoint_auth_method, "client_secret_post")
        self.assertEqual(github.email_endpoint, EMAILS_URL)
        self.assertEqual(github.validation_endpoint, USER_URL)
        self.assertIn("user:email", github.scope.split())


class TestIndependenceFromOidc(TestCodeFlowCommon):
    def test_token_map_never_overwrites_existing_keys(self):
        self.provider.code_flow_token_map = "uid:user_id login:name"
        result = self.provider._code_flow_map_token_values(
            {"uid": "1", "login": "x", "name": "kept"}
        )
        self.assertEqual(result["user_id"], "1")
        self.assertEqual(result["name"], "kept")

    def test_malformed_token_map_raises_value_error(self):
        self.provider.code_flow_token_map = "no-colon"
        with self.assertRaises(ValueError):
            self.provider._code_flow_map_token_values({})

    def test_does_not_redeclare_fields_of_other_addons(self):
        fields_ = self.env["auth.oauth.provider"]._fields
        for name in ("use_code_flow", "code_flow_token_endpoint"):
            self.assertEqual(fields_[name]._module, "auth_oauth_code_flow")
        if "flow" in fields_:  # auth_oidc installed: its field must stay untouched
            self.assertNotIn("access_token_code", dict(fields_["flow"].selection))
