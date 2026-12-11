# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import json
import logging
from contextlib import ExitStack, contextmanager
from unittest.mock import Mock, patch

import requests

from odoo.exceptions import AccessDenied
from odoo.tests.common import TransactionCase

from ..utils import store_transaction

TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"
EMAILS_URL = "https://api.github.com/user/emails"
BASE_URL = "http://localhost:8069/"

USER_MODULE = "odoo.addons.auth_oauth_code_flow.models.res_users"
TOKEN_OK = {"access_token": "gho_tok", "token_type": "bearer", "scope": "user:email"}
PROFILE = {"id": 12345678, "login": "john-doe", "name": "John Doe", "email": None}
MODULE_LOGGER = "odoo.addons.auth_oauth_code_flow"
# client secret, access token, authorization code, PKCE verifier
SECRETS = ("gh_client_secret", "gho_tok", "the_code", "v" * 43)

# Modules whose ``res.users`` overrides are part of what this addon is tested
# against. Overrides of any other installed addon are not.
TRUSTED_MODULES = frozenset(
    {"base", "auth_signup", "auth_oauth", "auth_oidc", "auth_oauth_code_flow"}
)
# The res.users methods on the OAuth sign-in / sign-up path of this addon.
ISOLATED_METHODS = (
    "auth_oauth",
    "_auth_oauth_validate",
    "_auth_oauth_signin",
    "_generate_signup_values",
    "signup",
)

MODULE_LOGGER = "odoo.addons.auth_oauth_code_flow"
RES_USERS_LOGGER = f"{MODULE_LOGGER}.models.res_users"


def make_response(
    body=None, status=200, content_type="application/json", raw=None, url=""
):
    """A real requests.Response, so .ok/.text/.json() behave like production."""
    response = requests.models.Response()
    response.status_code = status
    response._content = raw if raw is not None else json.dumps(body).encode()
    response.headers["Content-Type"] = content_type
    response.url = url
    return response


class FakeHttp:
    """Records outgoing requests and answers from a url -> response table."""

    def __init__(self, post=None, get=None):
        self.post_answer = post
        self.get_answers = get or {}
        self.posts = []
        self.gets = []

    def _post(self, url, data=None, headers=None, auth=None, **kwargs):
        self.posts.append(
            {"url": url, "data": data, "headers": headers, "auth": auth, **kwargs}
        )
        if isinstance(self.post_answer, Exception):
            raise self.post_answer
        return self.post_answer

    def _get(self, url, headers=None, **kwargs):
        self.gets.append({"url": url, "headers": headers, **kwargs})
        answer = self.get_answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise requests.ConnectionError(f"unexpected url {url}")
        return answer

    @contextmanager
    def patched(self):
        with (
            patch("requests.post", side_effect=self._post),
            patch("requests.get", side_effect=self._get),
        ):
            yield self


def _passthrough(cls, name):
    def method(self, *args, **kwargs):
        return getattr(super(cls, self), name)(*args, **kwargs)

    method.__name__ = name
    return method


@contextmanager
def without_foreign_overrides(
    model, method_names=ISOLATED_METHODS, trusted=TRUSTED_MODULES
):
    """Run with other addons' overrides of ``method_names`` turned into no-ops.

    All addons of a repository are installed in the same database by the OCA
    CI, so an unrelated addon extending the same ``res.users`` methods (for
    instance one that refuses unknown OAuth identities, or expects an extra
    key in ``params``) would otherwise make these tests depend on it. Inside
    this context every override defined by a module outside ``trusted``
    simply calls the next method in the MRO. Nothing is changed outside the
    context, and no production code is involved.
    """
    with ExitStack() as stack:
        for cls in type(model).__mro__:
            parts = cls.__module__.split(".")
            if parts[:2] != ["odoo", "addons"] or len(parts) < 3:
                continue
            if parts[2] in trusted:
                continue
            for name in method_names:
                if name in vars(cls):
                    stack.enter_context(
                        patch.object(cls, name, _passthrough(cls, name))
                    )
        yield


class ListHandler(logging.Handler):
    """Collects the formatted lines (including tracebacks) of a logger."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


class TestCodeFlowCommon(TransactionCase):
    # Tests of this addon run against core, auth_oidc and this addon only.
    # Coexistence with other addons is covered by dedicated compatibility
    # tests, which set this to False.
    isolate_foreign_overrides = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.provider = cls.env["auth.oauth.provider"].create(
            {
                "name": "GitHub test",
                "client_id": "gh_client_id",
                "client_secret": "gh_client_secret",
                "flow": "access_token_code",
                "auth_endpoint": "https://github.com/login/oauth/authorize",
                "token_endpoint": TOKEN_URL,
                "validation_endpoint": USER_URL,
                "email_endpoint": EMAILS_URL,
                "scope": "read:user user:email",
                "token_endpoint_auth_method": "client_secret_post",
                "use_pkce": True,
                "enabled": True,
                "body": "GitHub",
            }
        )
        cls.Users = cls.env["res.users"]

    def setUp(self):
        super().setUp()
        self.session = {}
        fake_request = Mock()
        fake_request.httprequest.url_root = BASE_URL
        fake_request.session = self.session
        patcher = patch(USER_MODULE + ".request", fake_request)
        patcher.start()
        self.addCleanup(patcher.stop)
        if self.isolate_foreign_overrides:
            stack = ExitStack()
            stack.enter_context(without_foreign_overrides(self.Users))
            self.addCleanup(stack.close)

    # -- helpers ------------------------------------------------------
    def _begin(self, provider=None, verifier="v" * 43, nonce="nonce-1"):
        provider = provider or self.provider
        store_transaction(self.session, provider.id, nonce, verifier)
        return self._params(provider, nonce)

    def _params(self, provider, nonce, code="the_code"):
        return {
            "code": code,
            "state": json.dumps(
                {"d": self.env.cr.dbname, "p": provider.id, "n": nonce}
            ),
        }

    def _http(self, token=None, profile=None, emails=None):
        if profile is None:
            profile = PROFILE.copy()
        get = {}
        if profile is not None:
            get[USER_URL] = (
                profile
                if isinstance(profile, requests.Response | Exception)
                else make_response(profile)
            )
        if emails is not None:
            get[EMAILS_URL] = (
                emails
                if isinstance(emails, requests.Response | Exception)
                else make_response(emails)
            )
        post = token if token is not None else make_response(TOKEN_OK)
        return FakeHttp(post=post, get=get)

    def _login(self, http, params=None):
        params = params or self._begin()
        with http.patched():
            return self.Users.auth_oauth(self.provider.id, params)

    def _assert_denied(self, http, params=None):
        users_before = self.Users.with_context(active_test=False).search_count([])
        with self.assertRaises(AccessDenied):
            self._login(http, params)
        self.assertEqual(
            self.Users.with_context(active_test=False).search_count([]), users_before
        )

    @contextmanager
    def _no_log_noise(self):
        logging.disable(logging.CRITICAL)
        try:
            yield
        finally:
            logging.disable(logging.NOTSET)
