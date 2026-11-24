"""Seller HTTP contract; fake store isolates the concurrently implemented domain."""
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from license_server.admin import install_admin


class FakeStore:
    def __init__(self):
        self.calls = []
        self.note = '<script>alert("note")</script>'

    def plans(self):
        return [dict(code="monthly", name="月卡", price_cents=1500, months=1),
                dict(code="half_year", name="半年卡", price_cents=7000, months=6),
                dict(code="permanent", name="永久卡", price_cents=12000, months=None)]

    def issue(self, machine_code, plan_code, order_note=""):
        self.calls.append(("issue", machine_code, plan_code, order_note))
        return dict(id=1, code="ONE-TIME-SECRET")

    def licenses(self):
        return [dict(id=1, machine_code="MACHINE-A", plan_code="monthly", expires_at=None, blocked=False,
                     session_token="NEVER-RENDER-SESSION")]

    def codes(self):
        return [dict(id=1, machine_code="MACHINE-A", plan_code="monthly", price_cents=1500,
                     months=1, status="unused", order_note=self.note, created_at=1,
                     code="NEVER-RENDER-CODE")]

    def audit(self):
        return [dict(id=1, action="issue", details=dict(reason=self.note, code="AUDIT-SECRET",
                     session_token="AUDIT-SESSION"), created_at=1)]

    def set_status(self, license_id, blocked, reason):
        self.calls.append(("status", license_id, blocked, reason))

    def rebind(self, license_id, machine_code, reason):
        self.calls.append(("rebind", license_id, machine_code, reason))
        return dict(id=2, code="TRANSFER-SECRET")

    def reissue(self, code_id, reason):
        self.calls.append(("reissue", code_id, reason))
        return dict(id=3, code="REISSUE-SECRET")

    def revoke_code(self, code_id, reason):
        self.calls.append(("revoke", code_id, reason))

    def update_plan(self, plan_code, price_cents, months):
        self.calls.append(("plan", plan_code, price_cents, months))


def csrf(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.text).group(1)


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.settings = SimpleNamespace(admin_username="seller", admin_password_hash="encoded",
                                        admin_session_secret="test-secret-" * 4, production=False,
                                        admin_session_seconds=1800)
        self.password_patch = patch("license_server.admin.verify_password", side_effect=lambda p, h: p == "correct-password")
        self.password_patch.start()
        self.addCleanup(self.password_patch.stop)
        self.app = FastAPI()
        install_admin(self.app, self.store, self.settings)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def login(self, client=None):
        client = client or self.client
        token = csrf(client.get("/admin/login"))
        response = client.post("/admin/login", data=dict(username="seller", password="correct-password", csrf_token=token), follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        return csrf(client.get("/admin"))

    def test_unauthenticated_reads_redirect_and_writes_cannot_mutate(self):
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 303)
        response = self.client.post("/admin/issue", data={"machine_code": "M", "plan_code": "monthly"}, follow_redirects=False)
        self.assertIn(response.status_code, (303, 401, 403))
        self.assertEqual(self.store.calls, [])

    def test_login_requires_preauth_csrf_and_same_origin(self):
        data = dict(username="seller", password="correct-password")
        self.assertEqual(self.client.post("/admin/login", data=data).status_code, 403)
        data["csrf_token"] = csrf(self.client.get("/admin/login"))
        self.assertEqual(self.client.post("/admin/login", data=data, headers={"Origin": "https://evil.invalid"}).status_code, 403)
        self.assertEqual(self.client.post("/admin/login", data=data, headers={"Origin": "http://testserver"}, follow_redirects=False).status_code, 303)
        self.assertEqual(self.client.post("/admin/login", data=data).status_code, 403)

    def test_login_throttled_with_generic_error(self):
        token = csrf(self.client.get("/admin/login"))
        statuses = []
        for _ in range(7):
            response = self.client.post("/admin/login", data=dict(username="seller", password="wrong", csrf_token=token))
            statuses.append(response.status_code)
        self.assertIn(429, statuses)
        self.assertNotIn("encoded", response.text)

    def test_loopback_embedded_browser_opaque_origin_with_same_origin_metadata(self):
        for origin in ('null',''):
            with self.subTest(origin=origin),TestClient(self.app,base_url='http://127.0.0.1:8765',client=('127.0.0.1',53210)) as client:
                token=csrf(client.get('/admin/login'))
                response=client.post('/admin/login',data=dict(username='seller',password='correct-password',csrf_token=token),
                    headers={'Origin':origin,'Sec-Fetch-Site':'same-origin'},follow_redirects=False)
                self.assertEqual(response.status_code,303,response.text)
                self.assertEqual(client.get('/admin').status_code,200)

    def test_opaque_origin_needs_loopback_metadata_csrf_and_nonproduction(self):
        for host,site,token_ok,production in [
                ('127.0.0.1','cross-site',True,False),('127.0.0.1','',True,False),
                ('192.0.2.10','same-origin',True,False),('127.0.0.1','same-origin',False,False),
                ('127.0.0.1','same-origin',True,True)]:
            with self.subTest(host=host,site=site,csrf=token_ok,production=production):
                app=FastAPI()
                settings=SimpleNamespace(**{**vars(self.settings),'production':production})
                install_admin(app,self.store,settings)
                with TestClient(app,base_url=('https' if production else 'http')+'://127.0.0.1:8765',client=(host,53210)) as client:
                    token=csrf(client.get('/admin/login'))
                    response=client.post('/admin/login',data=dict(username='seller',password='correct-password',csrf_token=token if token_ok else 'wrong'),
                        headers={'Origin':'null','Sec-Fetch-Site':site},follow_redirects=False)
                    self.assertEqual(response.status_code,403)

    def test_csrf_logout_and_cookie_security(self):
        token = self.login()
        self.assertEqual(self.client.post("/admin/issue", data=dict(csrf_token="wrong")).status_code, 403)
        self.assertEqual(self.client.get("/admin/logout").status_code, 405)
        self.assertEqual(self.client.post("/admin/logout", content="", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code, 403)
        response = self.client.post("/admin/logout", data=dict(csrf_token=token), follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 303)

    def test_production_cookie_and_headers(self):
        app = FastAPI()
        self.settings.production = True
        install_admin(app, self.store, self.settings)
        with TestClient(app, base_url="https://testserver") as client:
            response = client.get("/admin/login")
            cookie = response.headers["set-cookie"].lower()
            for expected in ("httponly", "samesite=strict", "secure"):
                self.assertIn(expected, cookie)
            self.login(client)
            response = client.get("/admin")
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertIn("frame-ancestors 'none'", response.headers["content-security-policy"])
            self.assertNotIn("unsafe-inline", response.headers["content-security-policy"])
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_dashboard_escapes_notes_and_never_renders_secret_history(self):
        self.login()
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 200)
        self.assertIn("&lt;script&gt;", response.text)
        self.assertNotIn("<script>", response.text)
        for value in ("NEVER-RENDER-SESSION", "NEVER-RENDER-CODE", "AUDIT-SECRET", "AUDIT-SESSION"):
            self.assertNotIn(value, response.text)

    def test_all_seller_actions_and_code_shown_only_in_direct_response(self):
        token = self.login()
        response = self.client.post("/admin/issue", data=dict(csrf_token=token, machine_code="MACHINE-A", plan_code="monthly", order_note="order 7"))
        self.assertIn("ONE-TIME-SECRET", response.text)
        self.assertNotIn("ONE-TIME-SECRET", self.client.get("/admin").text)
        actions = [("/admin/licenses/1/status", dict(blocked="1", reason="refund")),
                   ("/admin/licenses/1/status", dict(blocked="0", reason="resolved")),
                   ("/admin/licenses/1/rebind", dict(machine_code="MACHINE-B", reason="new PC")),
                   ("/admin/codes/1/reissue", dict(reason="lost")),
                   ("/admin/codes/1/revoke", dict(reason="refund")),
                   ("/admin/plans/monthly", dict(price_cents="1600", months="1"))]
        for url, data in actions:
            with self.subTest(url=url, data=data):
                token = csrf(self.client.get("/admin"))
                response = self.client.post(url, data=dict(csrf_token=token, **data), follow_redirects=False)
                self.assertIn(response.status_code, (200, 303))
        self.assertIn(("status", 1, False, "resolved"), self.store.calls)
        self.assertIn(("rebind", 1, "MACHINE-B", "new PC"), self.store.calls)
        self.assertIn(("plan", "monthly", 1600, 1), self.store.calls)
        self.assertEqual(len(self.store.calls), 7)

    def test_reason_validation_and_bounded_form_body(self):
        token = self.login()
        for url, data in [("/admin/licenses/1/status", {"blocked": "0"}),
                          ("/admin/licenses/1/rebind", {"machine_code": "B"}),
                          ("/admin/codes/1/revoke", {})]:
            token = csrf(self.client.get("/admin"))
            self.assertEqual(self.client.post(url, data=dict(csrf_token=token, **data)).status_code, 400)
        self.assertEqual(self.store.calls, [])
        self.assertEqual(self.client.post("/admin/issue", content="x=" + "a" * 20000, headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code, 413)

    def test_successful_write_form_cannot_be_replayed(self):
        token = self.login()
        data = dict(csrf_token=token, machine_code="MACHINE-A", plan_code="monthly")
        self.assertEqual(self.client.post("/admin/issue", data=data).status_code, 200)
        self.assertEqual(self.client.post("/admin/issue", data=data).status_code, 403)
        self.assertEqual(len(self.store.calls), 1)

    def test_expired_session_and_replayed_logged_out_cookie_denied(self):
        with patch("license_server.admin.time.monotonic", return_value=1000):
            token = self.login()
        with patch("license_server.admin.time.monotonic", return_value=2801):
            self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 303)

    def test_logged_out_cookie_cannot_be_replayed(self):
        token = self.login()
        saved = self.client.cookies.get("license_admin_session")
        self.client.post("/admin/logout", data=dict(csrf_token=token))
        self.client.cookies.set("license_admin_session", saved, path="/admin")
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 303)

    def test_authenticated_cross_origin_actions_and_duplicate_fields_denied(self):
        token = self.login()
        response = self.client.post("/admin/issue", data=dict(csrf_token=token, machine_code="A", plan_code="monthly"), headers={"Origin": "https://evil.invalid"})
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/admin/issue", content="csrf_token=" + token + "&machine_code=A&machine_code=B", headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.store.calls, [])

    def test_invalid_numeric_fields_and_long_notes_denied(self):
        token = self.login()
        self.assertEqual(self.client.post("/admin/issue", data=dict(csrf_token=token, machine_code="A", plan_code="monthly", order_note="x" * 257)).status_code, 400)
        for months in ("0", "121", "-1", "1.5"):
            token = csrf(self.client.get("/admin"))
            self.assertEqual(self.client.post("/admin/plans/monthly", data=dict(csrf_token=token, price_cents="1500", months=months)).status_code, 400)
        self.assertEqual(self.store.calls, [])

    def test_unexpected_store_error_does_not_leak(self):
        token = self.login()
        with patch.object(self.store, "issue", side_effect=RuntimeError("DATABASE PASSWORD secret")):
            response = self.client.post("/admin/issue", data=dict(csrf_token=token, machine_code="A", plan_code="monthly"))
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("DATABASE PASSWORD", response.text)


class RealStoreAdminTests(unittest.TestCase):
    def test_real_scrypt_sqlite_seller_lifecycle_and_audit(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from license_shared.protocol import encode_key
        from license_server.security import hash_password
        from license_server.settings import Settings
        from license_server.store import LicenseError, LicenseStore

        with tempfile.TemporaryDirectory() as directory:
            database = "sqlite:///" + (Path(directory) / "admin.db").as_posix()
            private = Ed25519PrivateKey.generate()
            settings = Settings(database_url=database, pepper="p" * 48,
                                signing_private_key=encode_key(private.private_bytes_raw()),
                                public_key=encode_key(private.public_key().public_bytes_raw()),
                                admin_username="seller", admin_password_hash=hash_password("correct-password"),
                                admin_session_secret="s" * 48).validate()
            store = LicenseStore(database, settings.pepper)
            self.addCleanup(store.close)
            app = FastAPI()
            install_admin(app, store, settings)
            with TestClient(app) as client:
                login_token = csrf(client.get("/admin/login"))
                response = client.post("/admin/login", data=dict(csrf_token=login_token, username="seller", password="wrong"))
                self.assertEqual(response.status_code, 401)
                response = client.post("/admin/login", data=dict(csrf_token=login_token, username="seller", password="correct-password"), follow_redirects=False)
                self.assertEqual(response.status_code, 303)
                token = csrf(client.get("/admin"))

                def post(url, **data):
                    return client.post(url, data=dict(csrf_token=csrf(client.get('/admin')), **data), follow_redirects=False)

                def issued_code(response):
                    self.assertEqual(response.status_code, 200)
                    return re.search(r'readonly value="([^"]+)"', response.text).group(1)

                machine = "A" * 64
                code = issued_code(post("/admin/issue", machine_code=machine, plan_code="monthly", order_note="<img src=x onerror=alert(1)>"))
                active = store.activate(machine, code)
                license_id = active["license_id"]
                self.assertEqual(post(f"/admin/codes/1/reissue", reason="already used").status_code, 400)
                self.assertEqual(post(f"/admin/licenses/{license_id}/status", blocked="1", reason="refund").status_code, 303)
                with self.assertRaises(LicenseError):
                    store.verify(machine, active["session_token"])
                self.assertEqual(post(f"/admin/licenses/{license_id}/status", blocked="0", reason="resolved").status_code, 303)
                transfer = issued_code(post(f"/admin/licenses/{license_id}/rebind", machine_code="B" * 64, reason="new PC"))
                moved = store.activate("B" * 64, transfer)
                self.assertEqual(moved["expires_at"], active["expires_at"])
                self.assertEqual(post("/admin/plans/monthly", price_cents="1600", months="2").status_code, 303)
                unused = issued_code(post("/admin/issue", machine_code="C" * 64, plan_code="monthly"))
                unused_id = store.codes()[0]["id"]
                replacement = issued_code(post(f"/admin/codes/{unused_id}/reissue", reason="lost"))
                with self.assertRaises(LicenseError):
                    store.activate("C" * 64, unused)
                replacement_id = store.codes()[0]["id"]
                self.assertEqual(post(f"/admin/codes/{replacement_id}/revoke", reason="refund").status_code, 303)
                with self.assertRaises(LicenseError):
                    store.activate("C" * 64, replacement)
                page = client.get("/admin")
                self.assertEqual(page.status_code, 200)
                self.assertIn("&lt;img", page.text)
                for secret_value in (code, transfer, unused, replacement, active["session_token"], moved["session_token"]):
                    self.assertNotIn(secret_value, page.text)
                    self.assertNotIn(secret_value, str(store.audit()))
                self.assertEqual(post("/admin/logout").status_code, 303)
                actions = {entry["action"] for entry in store.audit()}
                self.assertTrue({"admin_login", "admin_logout", "issue", "activate", "block", "restore", "rebind", "update_plan", "reissue", "revoke_code"}.issubset(actions))
            store.close()


if __name__ == "__main__":
    unittest.main()
