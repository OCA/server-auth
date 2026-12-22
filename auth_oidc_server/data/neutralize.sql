-- remove the signing key: tokens signed by a copy would be valid in production
DELETE FROM ir_config_parameter
 WHERE key = 'auth_oidc_server.private_key';

-- remove the secrets of the apps
UPDATE oidc_server_client
   SET client_secret_hash = NULL;
