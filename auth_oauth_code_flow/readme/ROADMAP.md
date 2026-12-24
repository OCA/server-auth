- OpenID Connect providers must use the ``id_token_code`` flow of
  ``auth_oidc``; this flow does not validate ID tokens.
- The *Data URL* field of Odoo core is not supported by this flow.
- ``auth_oidc`` keeps one static ``code_verifier`` per provider; this
  module does not change that for the OpenID Connect flows.
