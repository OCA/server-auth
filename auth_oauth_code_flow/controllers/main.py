# Copyright 2026 KOBROS-TECH LTD <https://www.kobros-tech.com>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import json
import logging
import secrets
from urllib.parse import parse_qsl, urlencode, urlsplit

from odoo.http import request

from odoo.addons.auth_oidc.controllers.main import OpenIDLogin

from ..utils import pkce_challenge, store_transaction

_logger = logging.getLogger(__name__)


class OAuthCodeFlowLogin(OpenIDLogin):
    def list_providers(self):
        providers = super().list_providers()
        for provider in providers:
            if provider.get("flow") != "access_token_code":
                continue
            params = dict(parse_qsl(urlsplit(provider["auth_link"]).query))
            params["response_type"] = "code"
            # One transaction per rendered link: the nonce rides in ``state``,
            # the PKCE verifier stays in the server-side session.
            nonce = secrets.token_urlsafe(16)
            try:
                state = json.loads(params.get("state") or "{}")
            except ValueError:
                state = {}
            state["n"] = nonce
            params["state"] = json.dumps(state)
            verifier = None
            if provider.get("use_pkce"):
                verifier = secrets.token_urlsafe(48)
                params["code_challenge"] = pkce_challenge(verifier)
                params["code_challenge_method"] = "S256"
            store_transaction(request.session, provider["id"], nonce, verifier)
            provider["auth_link"] = "{}?{}".format(
                provider["auth_endpoint"], urlencode(params)
            )
        return providers
