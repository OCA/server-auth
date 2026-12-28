# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).
import re
from os import utime

from odoo.http import root
from odoo.tests import HttpCase, JsonRpcException, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestIrHttp(HttpCase):
    def test_expired_session(self):
        login = new_test_user(self.env, "timeout_user").login
        self.authenticate(login, login)
        utime(root.session_store.get_session_filename(self.session.sid), (0, 0))
        with self.assertRaisesRegex(JsonRpcException, "SessionExpiredException"):
            self.make_jsonrpc_request("/web/session/get_session_info")
        # The user can log in again
        page = self.url_open("/web/login").text
        csrf_token = re.search(r'name="csrf_token" value="(\w+)"', page)[1]
        data = {"login": login, "password": login, "csrf_token": csrf_token}
        response = self.url_open("/web/login", data, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
