# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo.tests.common import TransactionCase


class TestUserLogView(TransactionCase):
    def test_views_and_action(self):
        action = self.env.ref("user_log_view.action_user_log")
        self.assertEqual(action.res_model, "res.users.log")
        user_form = self.env["res.users"].get_view(
            view_id=self.env.ref("base.view_users_form").id,
            view_type="form",
        )
        self.assertIn("user_log_view.action_user_log", user_form["arch"])
        Log = self.env["res.users.log"]
        for view_type in ("list", "form", "search"):
            view = Log.get_view(view_type=view_type)
            self.assertTrue(view["arch"])
