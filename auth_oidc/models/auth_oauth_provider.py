# Copyright 2016 ICTSTUDIO <http://www.ictstudio.eu>
# Copyright 2021 ACSONE SA/NV <https://acsone.eu>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import base64
import logging
import secrets

import requests

from odoo import api, fields, models, tools

try:
    import jwt
except ImportError:
    logging.getLogger(__name__).debug("pyjwt library not installed")


class AuthOauthProvider(models.Model):
    _inherit = "auth.oauth.provider"

    flow = fields.Selection(
        [
            ("access_token", "OAuth2"),
            ("id_token_code", "OpenID Connect (authorization code flow)"),
            ("id_token", "OpenID Connect (implicit flow, not recommended)"),
        ],
        string="Auth Flow",
        required=True,
        default="access_token",
    )
    token_map = fields.Char(
        help="Some Oauth providers don't map keys in their responses "
        "exactly as required.  It is important to ensure user_id and "
        "email at least are mapped. For OpenID Connect user_id is "
        "the sub key in the standard."
    )
    client_secret = fields.Char(
        help="Used in OpenID Connect authorization code flow for confidential clients.",
    )
    code_verifier = fields.Char(
        default=lambda self: secrets.token_urlsafe(32), help="Used for PKCE."
    )
    validation_endpoint = fields.Char(required=False)
    token_endpoint = fields.Char(
        string="Token URL", help="Required for OpenID Connect authorization code flow."
    )
    jwks_uri = fields.Char(string="JWKS URL", help="Required for OpenID Connect.")

    @tools.ormcache("self.jwks_uri", "kid")
    def _get_keys(self, kid):
        r = requests.get(self.jwks_uri, timeout=10)
        r.raise_for_status()
        response = r.json()
        # the keys returned here should follow
        # JWS Notes on Key Selection
        # https://datatracker.ietf.org/doc/html/draft-ietf-jose-json-web-signature#appendix-D
        return [
            key
            for key in response["keys"]
            if kid is None or key.get("kid", None) == kid
        ]

    def _map_token_values(self, res):
        if self.token_map:
            for pair in self.token_map.split(" "):
                from_key, to_key = (k.strip() for k in pair.split(":", 1))
                if to_key not in res:
                    res[to_key] = res.get(from_key, "")
        return res

    def _parse_id_token(self, id_token, access_token):
        self.ensure_one()
        res = {}
        header = jwt.get_unverified_header(id_token)
        res.update(self._decode_id_token(access_token, id_token, header.get("kid")))
        res.update(self._map_token_values(res))
        return res

    def _decode_id_token(self, access_token, id_token, kid):
        keys = self._get_keys(kid)
        if len(keys) > 1 and kid is None:
            # https://openid.net/specs/openid-connect-core-1_0.html#rfc.section.10.1
            # If there are multiple keys in the referenced JWK Set document, a kid
            # value MUST be provided in the JOSE Header.
            raise jwt.InvalidTokenError(
                "OpenID Connect requires kid to be set if there is more"
                " than one key in the JWKS"
            )
        algorithms = ["RS256"]
        alg = jwt.get_unverified_header(id_token).get("alg")
        error = None
        # we accept multiple keys with the same kid in case a key gets rotated.
        for key in keys:
            if alg not in algorithms:
                error = jwt.InvalidAlgorithmError(
                    "The specified alg value is not allowed"
                )
                continue
            # like python-jose, a key that cannot be loaded stops the login
            public_key = jwt.PyJWK(key, algorithm=alg).key
            try:
                values = jwt.decode(
                    id_token,
                    public_key,
                    algorithms=algorithms,
                    audience=self.client_id,
                    # like python-jose: optional aud, no clock check on iat
                    options={
                        "verify_aud": "aud" in self._unverified_claims(id_token),
                        "verify_iat": False,
                    },
                )
                self._validate_iat(values)
                self._validate_at_hash(values, access_token, alg)
                return values
            except jwt.PyJWTError as e:
                error = e
        if error:
            raise error
        return {}

    @api.model
    def _unverified_claims(self, id_token):
        return jwt.decode(id_token, options={"verify_signature": False})

    @api.model
    def _validate_iat(self, values):
        if "iat" not in values:
            return
        try:
            int(values["iat"])
        except (TypeError, ValueError, OverflowError):
            raise jwt.InvalidIssuedAtError(
                "Issued At claim (iat) must be an integer."
            ) from None

    @api.model
    def _validate_at_hash(self, values, access_token, alg):
        # https://openid.net/specs/openid-connect-core-1_0.html#CodeIDToken
        if "at_hash" not in values:
            return
        if not access_token:
            raise jwt.InvalidTokenError(
                "No access_token provided to compare against at_hash claim."
            )
        digest = jwt.get_algorithm_by_name(alg).compute_hash_digest(
            access_token.encode("utf-8")
        )
        at_hash = base64.urlsafe_b64encode(digest[: len(digest) // 2]).rstrip(b"=")
        if values["at_hash"] != at_hash.decode("ascii"):
            raise jwt.InvalidTokenError("at_hash claim does not match access_token.")
