"""Real loopback HTTP seller -> issue -> buyer -> model fixture -> revoke.

No real provider, browser, desktop input or student data is used.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import requests
import uvicorn
from license_shared.protocol import encode_key
from license_server.app import create_app
from license_server.settings import Settings
from license_server.security import hash_password
from licensing.client import LicenseClient, LicenseDenied
from replica.core import AppStore,DEFAULTS,GradingService


class EndToEndTests(unittest.TestCase):
    def test_seller_issue_buyer_grade_revoke_over_real_http(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);key=Ed25519PrivateKey.generate()
            settings=Settings(database_url='sqlite:///'+(root/'db.sqlite').as_posix(),pepper='p'*40,
                signing_private_key=encode_key(key.private_bytes_raw()),public_key=encode_key(key.public_key().public_bytes_raw()),
                admin_username='seller',admin_password_hash=hash_password('test-local-password-123'),admin_session_secret='s'*40)
            app=create_app(settings)
            listener=socket.socket();listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False))
            thread=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True);thread.start()
            model_calls=[]
            class Model(BaseHTTPRequestHandler):
                def log_message(self,*args): pass
                def do_POST(self):
                    model_calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                    content=dict(score=8.5,student_answer='匿名样例',analysis='本机测试模型返回，非真实评分')
                    body=json.dumps({'choices':[{'message':{'content':json.dumps(content,ensure_ascii=False)}}]}).encode()
                    self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            model=ThreadingHTTPServer(('127.0.0.1',0),Model)
            model_thread=threading.Thread(target=model.serve_forever,daemon=True);model_thread.start()
            try:
                deadline=time.monotonic()+5
                while not server.started and time.monotonic()<deadline: time.sleep(.01)
                self.assertTrue(server.started)
                base=f'http://127.0.0.1:{port}'
                with requests.Session() as seller:
                    seller.trust_env=False
                    def csrf(page): return re.search(r'name="csrf_token" value="([^"]+)"',page).group(1)
                    token=csrf(seller.get(base+'/admin/login',timeout=3).text)
                    response=seller.post(base+'/admin/login',data=dict(csrf_token=token,username='seller',password='test-local-password-123'),timeout=3)
                    self.assertEqual(response.status_code,200)
                    token=csrf(response.text)
                    issued=seller.post(base+'/admin/issue',data=dict(csrf_token=token,machine_code='A'*64,plan_code='monthly',order_note='local automated fixture'),timeout=3)
                    self.assertEqual(issued.status_code,200)
                    code=re.search(r'readonly value="([^"]+)"',issued.text).group(1)
                    buyer=LicenseClient(base,settings.public_key,root/'buyer',machine_code='A'*64,allow_loopback=True)
                    grant=buyer.activate(code);self.assertTrue(grant['active'])
                    self.assertTrue(buyer.require_active()['active'])
                    cfg=dict(DEFAULTS,base_url=f'http://127.0.0.1:{model.server_port}/v1',question='匿名本机测试题')
                    grading=GradingService(cfg,authorize=buyer.require_active)
                    result=grading.grade(student_text='匿名样例')
                    self.assertEqual(result['score'],8.5)
                    local=AppStore(root/'records');local.save_record(result)
                    local.export_csv(root/'results.csv')
                    token=csrf(seller.get(base+'/admin',timeout=3).text)
                    blocked=seller.post(base+f"/admin/licenses/{grant['license_id']}/status",data=dict(csrf_token=token,blocked='1',reason='本机撤销测试'),timeout=3)
                    self.assertEqual(blocked.status_code,200)
                    with self.assertRaises(LicenseDenied): grading.grade(student_text='不得调用模型')
                    self.assertEqual(len(model_calls),1)
                    self.assertEqual(len(local.list_records()),1)
                    self.assertTrue((root/'results.csv').is_file())
                    # No plaintext code/session secret in seller history or audit.
                    dashboard=seller.get(base+'/admin',timeout=3).text
                    self.assertNotIn(code,dashboard);self.assertNotIn(grant['session_token'],dashboard)
            finally:
                server.should_exit=True;thread.join(timeout=5);listener.close();app.state.store.close()
                model.shutdown();model.server_close();model_thread.join(timeout=2)


if __name__=='__main__': unittest.main()
