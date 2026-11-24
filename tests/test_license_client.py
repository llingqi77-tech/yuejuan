"""Client security contracts using a real loopback HTTP server and Ed25519."""

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import requests

from licensing.client import LicenseClient, LicenseDenied, from_config, machine_code


MACHINE = "A" * 64
TOKEN = "private-session-token-123456789012345678901234567890"
CODE = "private-activation-code-123456789"


class LicenseClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private = Ed25519PrivateKey.generate()
        cls.public = base64.urlsafe_b64encode(cls.private.public_key().public_bytes_raw()).decode().rstrip("=")
        owner = cls

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.requests.append((self.path, body, dict(self.headers)))
                payload = dict(product="ai-grading-workstation", version=1,
                    machine_code=body["machine_code"], nonce=body["nonce"], active=True,
                    session_token=TOKEN, session_id="session-123", server_time=1800000000,
                    valid_until=1800000300, expires_at=1800000100,
                    plan_code="monthly", license_id=123)
                owner.change(payload)
                from license_shared.protocol import sign_payload
                private = base64.urlsafe_b64encode(owner.private.private_bytes_raw()).decode().rstrip("=")
                envelope = sign_payload(private, payload)
                if owner.tamper:
                    envelope["payload"]["plan_code"] = "permanent"
                raw = owner.raw if owner.raw is not None else json.dumps(envelope).encode()
                self.send_response(owner.status)
                self.send_header("Content-Type", "application/json")
                if owner.status == 302:
                    self.send_header("Location", owner.url + "/redirect-target")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if owner.partial_response is not None:
                    sent, release = owner.partial_response
                    sent.set()
                    self.wfile.write(raw[:1])
                    self.wfile.flush()
                    release.wait(3)
                    try:
                        self.wfile.write(raw[1:])
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                else:
                    self.wfile.write(raw)

            def log_message(self, *_args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        type(self).requests = []
        type(self).status = 200
        type(self).raw = None
        type(self).tamper = False
        type(self).partial_response = None
        type(self).change = staticmethod(lambda payload: None)

    def tearDown(self):
        self.temp.cleanup()

    def client(self, **kwargs):
        return LicenseClient(self.url, self.public, self.root, machine_code=MACHINE,
                             allow_loopback=True, **kwargs)

    def test_signed_activation_and_each_require_active_contacts_server(self):
        client = self.client()
        self.assertIsNone(client.session)
        self.assertTrue(client.activate(CODE)["active"])
        for _ in range(2):
            self.assertTrue(client.require_active()["active"])
        requests_seen = type(self).requests
        self.assertEqual([entry[0] for entry in requests_seen],
                         ["/api/v1/activate", "/api/v1/check", "/api/v1/check"])
        self.assertEqual(set(requests_seen[0][1]), {"product", "version", "machine_code", "code", "nonce"})
        self.assertEqual(set(requests_seen[1][1]), {"product", "version", "machine_code", "session_token", "nonce"})
        self.assertEqual(requests_seen[1][1]["session_token"], TOKEN)
        self.assertEqual(len({entry[1]["nonce"] for entry in requests_seen}), 3)
        self.assertTrue(all(len(entry[1]["nonce"]) >= 32 for entry in requests_seen))
        self.assertEqual(client.machine_code, MACHINE)

    def test_session_is_display_copy_and_cannot_grant_access(self):
        client = self.client()
        client.activate(CODE)
        display = client.session
        display["active"] = False
        self.assertTrue(client.session["active"])
        type(self).change = staticmethod(lambda p: p.update(active=False))
        with self.assertRaises(LicenseDenied):
            client.require_active()
        self.assertIsNone(client.session)

    def test_only_dpapi_encrypted_token_is_persisted_and_reload_checks_online(self):
        client = self.client()
        client.activate(CODE)
        files = list(self.root.rglob("*"))
        data = b"".join(path.read_bytes() for path in files if path.is_file())
        self.assertTrue(data)
        self.assertNotIn(TOKEN.encode(), data)
        self.assertNotIn(CODE.encode(), data)
        restored = self.client()
        self.assertIsNone(restored.session)
        self.assertTrue(restored.check()["active"])
        self.assertEqual(type(self).requests[-1][1]["session_token"], TOKEN)

    def test_missing_session_fails_without_request(self):
        with self.assertRaises(LicenseDenied):
            self.client().require_active()
        self.assertEqual(type(self).requests, [])

    def test_tampered_signature_never_persists_a_grant(self):
        type(self).tamper = True
        client = self.client()
        with self.assertRaises(LicenseDenied):
            client.activate(CODE)
        self.assertIsNone(client.session)
        self.assertFalse(any(p.is_file() for p in self.root.rglob("*")))

    def test_foreign_nonce_machine_product_and_version_are_denied(self):
        for field, value in [("nonce", "replayed-nonce" * 3), ("machine_code", "B" * 64),
                             ("product", "foreign-product"), ("version", 2)]:
            with self.subTest(field=field):
                type(self).change = staticmethod(lambda p, f=field, v=value: p.update({f: v}))
                with self.assertRaises(LicenseDenied):
                    self.client().activate(CODE)

    def test_server_decision_does_not_use_local_wall_clock_for_expiry(self):
        with patch("time.time", return_value=9999999999):
            self.assertTrue(self.client().activate(CODE)["active"])

    def test_server_inactive_denied_even_with_future_expiry(self):
        type(self).change = staticmethod(lambda p: p.update(active=False, expires_at=9999999999))
        with self.assertRaises(LicenseDenied):
            self.client().activate(CODE)

    def test_redirect_and_http_errors_are_denied_without_followup(self):
        for status in [302, 307, 401, 500]:
            with self.subTest(status=status):
                type(self).requests = []
                type(self).status = status
                with self.assertRaises(LicenseDenied):
                    self.client().activate(CODE)
                self.assertEqual(len(type(self).requests), 1)

    def test_malformed_duplicate_and_oversized_responses_are_denied(self):
        for raw in [b"not-json", b"[]", b'{"payload":{},"payload":{},"signature":"x"}',
                    b'{"payload":NaN}', b"x" * 65537]:
            with self.subTest(raw_size=len(raw)):
                type(self).raw = raw
                with self.assertRaises(LicenseDenied):
                    self.client().activate(CODE)

    def test_offline_after_activation_revokes_display_and_cached_grant(self):
        session = requests.Session()
        client = self.client(session=session)
        client.activate(CODE)
        with patch.object(session, "post", side_effect=requests.ConnectionError("contains " + CODE)):
            with self.assertRaises(LicenseDenied) as error:
                client.require_active()
        self.assertNotIn(CODE, str(error.exception))
        self.assertIsNone(client.session)

    def test_fixed_timeouts_redirect_policy_and_elapsed_limit(self):
        session = requests.Session()
        client = self.client(session=session)
        original = session.post
        options = []

        def capture(*args, **kwargs):
            options.append(kwargs)
            return original(*args, **kwargs)

        with patch.object(session, "post", side_effect=capture):
            client.activate(CODE)
        self.assertEqual(options[0]["timeout"], (3, 8))
        self.assertFalse(options[0]["allow_redirects"])
        with patch("licensing.client.time.monotonic", side_effect=[100.0] + [116.0] * 20):
            with self.assertRaises(LicenseDenied):
                client.require_active()
        self.assertIsNone(client.session)

    def test_elapsed_deadline_is_checked_without_buffering_slow_body(self):
        sent, release = threading.Event(), threading.Event()
        type(self).partial_response = (sent, release)
        client = self.client()
        errors = []

        def activate():
            try:
                client.activate(CODE)
            except LicenseDenied as error:
                errors.append(error)

        worker = threading.Thread(target=activate)
        try:
            with patch("licensing.client.time.monotonic", side_effect=lambda: 116.0 if sent.is_set() else 100.0):
                worker.start()
                self.assertTrue(sent.wait(1))
                worker.join(1)
                self.assertFalse(worker.is_alive(), "Elapsed deadline must reject before the response body finishes")
                self.assertEqual(len(errors), 1)
        finally:
            release.set()
            worker.join(2)

    def test_environment_netrc_credentials_are_never_sent(self):
        netrc = self.root / "netrc"
        netrc.write_text("machine 127.0.0.1 login unexpected password private\n")
        with patch.dict(os.environ, {"NETRC": str(netrc), "HTTP_PROXY": "http://127.0.0.1:1"}):
            self.client().activate(CODE)
        self.assertNotIn("Authorization", type(self).requests[-1][2])

    def test_urls_reject_remote_http_and_ambiguous_origins(self):
        for url, allow in [(self.url, False), ("http://example.com", True),
            ("http://127.0.0.1.evil.test", True), ("http://2130706433", True),
            ("http://127.1", True), ("https://user:secret@example.com", False),
            ("https://example.com/?x=1", False), ("https://example.com/#fragment", False),
            ("ftp://example.com", False), (" https://example.com", False),
            ("https://example.com/\\evil", False)]:
            with self.subTest(url=url):
                with self.assertRaises(LicenseDenied):
                    LicenseClient(url, self.public, self.root, machine_code=MACHINE, allow_loopback=allow)

    def test_explicit_literal_loopback_http_is_accepted(self):
        for url in ["http://127.0.0.1:8000", "http://[::1]:8000", "http://localhost:8000"]:
            self.assertIsInstance(LicenseClient(url, self.public, self.root, machine_code=MACHINE,
                                               allow_loopback=True), LicenseClient)

    def test_config_missing_or_malformed_fails_closed(self):
        config = self.root / "client_config.json"
        with self.assertRaises(LicenseDenied):
            from_config(config, self.root / "store")
        for value in [{}, {"server_url": self.url, "public_key": self.public, "allow_loopback": "false"}]:
            config.write_text(json.dumps(value))
            with self.assertRaises(LicenseDenied):
                from_config(config, self.root / "store")

    def test_default_config_ignores_working_directory_and_uses_shipped_source_root(self):
        import licensing.client as module
        bundle = self.root / "bundle"
        (bundle / "licensing").mkdir(parents=True)
        config = bundle / "client_config.json"
        config.write_text(json.dumps(dict(server_url=self.url, public_key=self.public, allow_loopback=True)))
        untrusted = self.root / "working-directory"
        untrusted.mkdir()
        (untrusted / "client_config.json").write_text("{}")
        original = Path.cwd()
        try:
            os.chdir(untrusted)
            with patch.object(module, "__file__", str(bundle / "licensing" / "client.py")), patch.object(module, "machine_code", return_value=MACHINE):
                client = from_config(store_dir=self.root / "state")
                self.assertTrue(client.activate(CODE)["active"])
        finally:
            os.chdir(original)

    def test_corrupt_dpapi_credential_fails_closed_without_plaintext_recovery(self):
        client = self.client()
        client.activate(CODE)
        credential = next(p for p in self.root.rglob("*") if p.is_file())
        credential.write_bytes(TOKEN.encode())
        recovered=self.client()
        with self.assertRaises(LicenseDenied): recovered.require_active()
        self.assertEqual(credential.read_bytes(),TOKEN.encode())
        self.assertTrue(recovered.activate(CODE)['active'])
        self.assertIsNone(recovered.credential_error)
        self.assertTrue(recovered.require_active()['active'])
        self.assertNotIn(TOKEN.encode(),credential.read_bytes())

    def test_changed_session_token_on_check_is_denied(self):
        client = self.client()
        client.activate(CODE)
        type(self).change = staticmethod(lambda p: p.update(session_token="foreign-session-token-123456789"))
        with self.assertRaises(LicenseDenied):
            client.check()
        self.assertIsNone(client.session)

    def test_config_uses_public_pinned_values_and_independent_default_store(self):
        config = self.root / "client_config.json"
        config.write_text(json.dumps(dict(server_url=self.url, public_key=self.public, allow_loopback=True)))
        with patch("licensing.client.machine_code", return_value=MACHINE), patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
            client = from_config(config)
            self.assertTrue(client.activate(CODE)["active"])
        self.assertTrue(any(p.is_file() for p in (self.root / "AIGradingCommercial").rglob("*")))

    def test_machine_identity_is_stable_product_scoped_and_missing_guid_denied(self):
        import winreg
        with patch.object(winreg, "QueryValueEx", return_value=("test-machine-guid", winreg.REG_SZ)):
            code = machine_code()
            self.assertEqual(code, machine_code())
            self.assertRegex(code, r"^[A-F0-9]{64}$")
            self.assertNotEqual(code, hashlib.sha256(b"test-machine-guid").hexdigest())
        with patch.object(winreg, "QueryValueEx", side_effect=OSError("not available")):
            with self.assertRaises(LicenseDenied):
                machine_code()

    def test_failed_dpapi_write_never_creates_plaintext_fallback(self):
        client = self.client()
        with patch("licensing.client._dpapi", side_effect=OSError("unavailable")):
            with self.assertRaises(LicenseDenied):
                client.activate(CODE)
        self.assertIsNone(client.session)
        self.assertFalse(any(p.is_file() for p in self.root.rglob("*")))

    def test_frozen_config_is_read_from_bundle_not_replaceable_exe_neighbor(self):
        import licensing.client as module
        bundle=self.root/'bundle';bundle.mkdir()
        (bundle/'client_config.json').write_text(json.dumps(dict(server_url=self.url,public_key=self.public,allow_loopback=True)))
        untrusted=self.root/'neighbor';untrusted.mkdir()
        (untrusted/'client_config.json').write_text('{}')
        with patch.object(module.sys,'frozen',True,create=True), patch.object(module.sys,'_MEIPASS',str(bundle),create=True), patch.object(module.sys,'executable',str(untrusted/'buyer.exe')), patch.object(module,'machine_code',return_value=MACHINE):
            client=from_config(store_dir=self.root/'frozenstate')
            self.assertTrue(client.activate(CODE)['active'])


if __name__ == "__main__":
    unittest.main()
