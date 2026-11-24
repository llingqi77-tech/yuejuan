"""Set up a loopback-only development service without replacing existing keys."""
import json
import os
from pathlib import Path
import secrets
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from license_server.cli import initialize
from license_server.settings import Settings


def main():
    state=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'AIGradingSeller'
    path=state/'server-settings.json'
    access=state/'seller-access.txt'
    if not path.exists():
        password='Demo-'+secrets.token_urlsafe(20)
        initialize(state,'seller',password)
        # Local operator-only bootstrap note, never copied into the buyer package.
        with access.open('x',encoding='utf8') as file:
            file.write('本机开发环境，勿作为正式服务器密码分发。\n账号：seller\n密码：'+password+'\n后台：http://127.0.0.1:8765/admin/login\n')
    settings=Settings.from_file(path)
    if settings.production: raise SystemExit('现有配置是正式环境，拒绝作为本机演练使用')
    config=dict(server_url=settings.public_origin,public_key=settings.public_key,allow_loopback=True)
    public=ROOT/'client_config.json'
    if public.exists() and json.loads(public.read_text(encoding='utf8'))!=config:
        raise SystemExit('现有买家公开配置不同，拒绝覆盖；请明确选择要发布的服务环境')
    public.write_text(json.dumps(config,indent=2),encoding='utf8')
    print('本机演练配置已就绪；未输出密码、服务端密钥或激活码。')
    print('服务配置：'+str(path));print('卖家登录说明：'+str(access))


if __name__=='__main__': main()
