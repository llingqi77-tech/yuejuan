import time
import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from license_shared.protocol import PRODUCT_ID, VERSION, encode_key, sign_payload, verify_payload, ProtocolError


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.private = encode_key(self.key.private_bytes_raw())
        self.public = encode_key(self.key.public_key().public_bytes_raw())
        self.now = int(time.time())
        self.machine = 'A' * 64
        self.nonce = 'request_nonce_' + 'x' * 30
        self.payload = dict(product=PRODUCT_ID, version=VERSION, machine_code=self.machine,
            nonce=self.nonce, active=True, server_time=self.now, valid_until=self.now + 300,
            session_token='s' * 43, session_id='id1', expires_at=None, plan_code='permanent', license_id=1)

    def verify(self, envelope, **kw):
        return verify_payload(self.public, envelope, machine_code=kw.get('machine_code', self.machine),
                              nonce=kw.get('nonce', self.nonce), now=kw.get('now', self.now))

    def test_signed_active_response(self):
        self.assertEqual(self.verify(sign_payload(self.private, self.payload)), self.payload)

    def test_tampered_payload_and_wrong_key(self):
        envelope = sign_payload(self.private, self.payload)
        envelope['payload']['active'] = False
        with self.assertRaises(ProtocolError): self.verify(envelope)

    def test_nonce_machine_product_and_version(self):
        for key, value in [('nonce', 'wrong'), ('machine_code', 'B'*64), ('product', 'other'), ('version', 2)]:
            payload = dict(self.payload, **{key: value})
            with self.subTest(key=key), self.assertRaises(ProtocolError):
                self.verify(sign_payload(self.private, payload))

    def test_expired_response_and_invalid_types(self):
        with self.assertRaises(ProtocolError): self.verify(sign_payload(self.private, self.payload), now=self.now+301)
        for key, value in [('active', 1), ('server_time', True), ('expires_at', 'never'), ('valid_until', self.now+9999)]:
            with self.subTest(key=key), self.assertRaises(ProtocolError):
                self.verify(sign_payload(self.private, dict(self.payload, **{key:value})))

    def test_no_local_clock_needed_when_nonce_and_signature_are_fresh(self):
        result = verify_payload(self.public, sign_payload(self.private, self.payload),
                                machine_code=self.machine, nonce=self.nonce)
        self.assertTrue(result['active'])


if __name__ == '__main__': unittest.main()
