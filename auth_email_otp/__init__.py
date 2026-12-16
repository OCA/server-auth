from . import controllers
from . import models
from . import wizards


def uninstall_hook(env):
    env["ir.config_parameter"].sudo().search(
        [("key", "=like", "auth_email_otp.%")]
    ).unlink()
