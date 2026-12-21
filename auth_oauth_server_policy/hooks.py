# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Initialize approval states for clients already present at installation."""


def post_init_hook(env):
    """Keep manual clients approved and notify administrators of pending clients."""
    clients = env["oauth.server.client"].sudo().with_context(active_test=False)
    clients.search([("registration_type", "=", "manual")]).write(
        {"approval_state": "approved"}
    )
    clients.search(
        [("approval_state", "=", "pending"), ("active", "=", True)]
    )._notify_pending()


def uninstall_hook(env):
    """Remove policy activities before uninstalling their activity type."""
    activity_type = env.ref(
        "auth_oauth_server_policy.mail_activity_type_client_approval",
        raise_if_not_found=False,
    )
    if activity_type:
        env["mail.activity"].sudo().with_context(active_test=False).search(
            [("activity_type_id", "=", activity_type.id)]
        ).unlink()
