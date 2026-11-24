"""Operator initialization and serving. Secrets are created once, never on app boot."""
import argparse
from dataclasses import asdict
import getpass
import json
import os
from pathlib import Path
import secrets
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from license_shared.protocol import encode_key
from .security import hash_password
from .settings import Settings


def _new_file(path,data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf8') as file:
        file.write(json.dumps(data,ensure_ascii=False,indent=2));file.flush();os.fsync(file.fileno())


def initialize(directory,username,password,*,public_origin='http://127.0.0.1:8765',database_url=None,production=False):
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=True)
    settings_path=directory/'server-settings.json';client_path=directory/'client_config.json'
    if settings_path.exists() or client_path.exists():
        raise FileExistsError('初始化文件已存在，拒绝替换密钥或重置授权；请使用现有配置启动')
    key=Ed25519PrivateKey.generate()
    settings=Settings(database_url=database_url or 'sqlite:///'+(directory/'licenses.sqlite').as_posix(),
        pepper=secrets.token_urlsafe(48),signing_private_key=encode_key(key.private_bytes_raw()),
        public_key=encode_key(key.public_key().public_bytes_raw()),admin_username=username,
        admin_password_hash=hash_password(password),admin_session_secret=secrets.token_urlsafe(48),
        public_origin=public_origin,production=production).validate()
    _new_file(settings_path,asdict(settings))
    _new_file(client_path,dict(server_url=public_origin,public_key=settings.public_key,allow_loopback=not production))
    return dict(settings_path=str(settings_path),client_config_path=str(client_path))


def main(argv=None):
    parser=argparse.ArgumentParser(description='自有阅卷产品授权服务（初始化不会覆盖旧密钥）')
    commands=parser.add_subparsers(dest='command',required=True)
    init=commands.add_parser('init');init.add_argument('--directory',required=True)
    init.add_argument('--username',default='seller');init.add_argument('--origin',default='http://127.0.0.1:8765')
    init.add_argument('--database-url');init.add_argument('--production',action='store_true')
    serve=commands.add_parser('serve');serve.add_argument('--settings',required=True)
    serve.add_argument('--host',default='127.0.0.1');serve.add_argument('--port',type=int,default=8765)
    args=parser.parse_args(argv)
    if args.command=='init':
        password=getpass.getpass('管理员密码（至少12字符，不回显）: ')
        if password!=getpass.getpass('再次输入: '): parser.error('两次输入不一致')
        result=initialize(args.directory,args.username,password,public_origin=args.origin,
                          database_url=args.database_url,production=args.production)
        print('初始化完成。仅 client_config.json 可以分发给买家；server-settings.json 必须保密。')
        print(result['settings_path']);print(result['client_config_path'])
    else:
        settings=Settings.from_file(args.settings)
        if not settings.production and args.host not in ('127.0.0.1','::1','localhost'):
            parser.error('开发服务只能监听本机回环地址；公网部署请使用正式配置')
        import uvicorn
        from .app import create_app
        uvicorn.run(create_app(settings),host=args.host,port=args.port,workers=1,
                    proxy_headers=settings.production,forwarded_allow_ips='127.0.0.1',access_log=False)


if __name__=='__main__': main()
