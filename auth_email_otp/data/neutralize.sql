-- crons and mail are off in a neutralized database, so codes cannot be sent:
-- turn email codes off, and password login back on
DELETE FROM ir_config_parameter
 WHERE key IN ('auth_email_otp.enabled', 'auth_email_otp.disable_password');
