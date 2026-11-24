"""Acceptance of the actual three executables using disposable local state."""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import requests
from licensing.client import LicenseClient,LicenseDenied
from license_server.cli import initialize


def verify(target):
    target=Path(target).resolve()
    results={}
    with tempfile.TemporaryDirectory(prefix='grading-build-acceptance-') as directory:
        temp=Path(directory)
        report=temp/'buyer-smoke.json'
        buyer=subprocess.run([str(target/'买家端/阅卷工作台.exe'),'--smoke','--smoke-report',str(report)],cwd=temp,
                             capture_output=True,timeout=45)
        if buyer.returncode!=0:
            raise RuntimeError('买家成品启动失败：'+(report.read_text(encoding='utf8') if report.exists() else '入口尚未运行，请查 DLL 依赖'))
        assert json.loads(report.read_text(encoding='utf8'))['ok'] is True
        results['buyer_exe_smoke_exit']=buyer.returncode
        console=subprocess.run([str(target/'卖家端/卖家控制台.exe'),'--smoke'],cwd=temp,capture_output=True,timeout=45)
        if console.returncode!=0: raise RuntimeError('卖家控制台成品启动失败')
        results['seller_exe_smoke_exit']=console.returncode
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        fixture=initialize(temp/'server','acceptance','local-test-fixture-password',public_origin=origin)
        public=json.loads(Path(fixture['client_config_path']).read_text(encoding='utf8'))
        with (temp/'server-log.txt').open('w',encoding='utf8') as log:
            process=subprocess.Popen([str(target/'卖家端/授权服务.exe'),'serve','--settings',fixture['settings_path'],'--port',str(port)],
                cwd=temp,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                with requests.Session() as seller:
                    seller.trust_env=False;deadline=time.monotonic()+25
                    seller.headers.update({'Origin':'null','Sec-Fetch-Site':'same-origin'})
                    while time.monotonic()<deadline:
                        if process.poll() is not None: raise RuntimeError('授权服务成品启动失败，请查看临时启动记录')
                        try:
                            if seller.get(origin+'/health',timeout=1).status_code==200: break
                        except requests.RequestException: pass
                        time.sleep(.1)
                    else: raise RuntimeError('授权服务成品启动超时')
                    def csrf(page): return re.search(r'name="csrf_token" value="([^"]+)"',page).group(1)
                    page=seller.get(origin+'/admin/login',timeout=3)
                    login=seller.post(origin+'/admin/login',data=dict(csrf_token=csrf(page.text),username='acceptance',password='local-test-fixture-password'),timeout=3)
                    assert login.status_code==200
                    issued=seller.post(origin+'/admin/issue',data=dict(csrf_token=csrf(login.text),machine_code='F'*64,plan_code='monthly',order_note='disposable binary acceptance'),timeout=3)
                    assert issued.status_code==200
                    code=re.search(r'readonly value="([^"]+)"',issued.text).group(1)
                    client=LicenseClient(origin,public['public_key'],temp/'buyer',machine_code='F'*64,allow_loopback=True)
                    grant=client.activate(code)
                    assert client.require_active()['active'] is True
                    page=seller.get(origin+'/admin',timeout=3)
                    blocked=seller.post(origin+f"/admin/licenses/{grant['license_id']}/status",data=dict(csrf_token=csrf(page.text),blocked='1',reason='disposable acceptance'),timeout=3)
                    assert blocked.status_code==200
                    try: client.require_active()
                    except LicenseDenied: pass
                    else: raise RuntimeError('停用后仍可验证')
                    results.update(server_exe_http='passed',seller_login_issue='passed',embedded_origin_login='passed',buyer_activate_check='passed',revoke_blocks='passed')
            finally:
                # Only our newly-created disposable process tree, never a named user app.
                if process.poll() is None:
                    if os.name=='nt': subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10)
                    else: process.terminate()
                    process.wait(timeout=10)
    output=ROOT/'analysis/commercial-acceptance'
    output.mkdir(parents=True,exist_ok=True)
    (output/'binary-acceptance.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--directory',default=str(ROOT/'delivery/commercial-local'))
    verify(parser.parse_args().directory)
