from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from license_shared.protocol import PRODUCT_ID, VERSION, encode_key, verify_payload
from license_server.app import create_app
from license_server.settings import Settings
from license_server.security import hash_password


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        key=Ed25519PrivateKey.generate()
        self.settings=Settings(database_url='sqlite:///'+(Path(self.temp.name)/'db.sqlite').as_posix(),
            pepper='p'*48, signing_private_key=encode_key(key.private_bytes_raw()),
            public_key=encode_key(key.public_key().public_bytes_raw()),admin_username='seller',
            admin_password_hash=hash_password('a-good-test-password'),admin_session_secret='s'*48,
            public_origin='http://127.0.0.1:8765',production=False)
        self.app=create_app(self.settings)
        self.client=TestClient(self.app,base_url='http://127.0.0.1:8765')
        self.machine='A'*64

    def tearDown(self):
        self.client.close(); self.app.state.store.close();self.temp.cleanup()

    def body(self,**kwargs):
        return dict(product=PRODUCT_ID,version=VERSION,machine_code=self.machine,nonce='fresh-request-nonce-123456789',**kwargs)

    def test_full_activation_check_and_immediate_block(self):
        issued=self.app.state.store.issue(self.machine,'monthly')
        body=self.body(code=issued['code'])
        response=self.client.post('/api/v1/activate',json=body)
        self.assertEqual(response.status_code,200,response.text)
        grant=verify_payload(self.settings.public_key,response.json(),machine_code=self.machine,nonce=body['nonce'])
        check=self.client.post('/api/v1/check',json=self.body(session_token=grant['session_token']))
        self.assertEqual(check.status_code,200)
        self.app.state.store.set_status(grant['license_id'],True,'退款')
        self.assertEqual(self.client.post('/api/v1/check',json=self.body(session_token=grant['session_token'])).status_code,403)

    def test_wrong_product_nonce_and_extra_sensitive_fields_rejected(self):
        for kwargs in [dict(product='foreign'),dict(nonce='short'),dict(api_key='should-not-accept')]:
            body=self.body(code='x'*30);body.update(kwargs)
            self.assertEqual(self.client.post('/api/v1/activate',json=body).status_code,422)

    def test_payload_limit_and_no_public_issuance(self):
        self.assertEqual(self.client.post('/api/v1/activate',content='x'*10000).status_code,413)
        self.assertNotEqual(self.client.post('/api/v1/issue',json={}).status_code,200)
        result=self.client.get('/health').json()
        self.assertNotIn('private',str(result));self.assertNotIn('password',str(result))

    def test_invalid_activation_is_rate_limited_and_not_echoed(self):
        secret='not-a-valid-code-'+'z'*30
        for _ in range(35): response=self.client.post('/api/v1/activate',json=self.body(code=secret))
        self.assertEqual(response.status_code,429)
        self.assertNotIn(secret,response.text)

    def test_production_refuses_insecure_origin_and_sqlite(self):
        from dataclasses import replace
        with self.assertRaises(ValueError): create_app(replace(self.settings,production=True))


if __name__=='__main__': unittest.main()
