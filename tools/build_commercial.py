"""Build distributable independent executables with a pinned public config."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import re
import subprocess
import sys
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]


def build(config_path,*,development=False,components=None,output_name=None):
    path=Path(config_path).resolve()
    config=json.loads(path.read_text(encoding='utf8'))
    if not isinstance(config.get('public_key'),str): raise ValueError('需要明确固定的授权公钥')
    origin=urlsplit(config['server_url'])
    if not development and (origin.scheme!='https' or config.get('allow_loopback')):
        raise ValueError('正式买家包必须指向 HTTPS 服务且禁用开发回环开关')
    if development and origin.hostname not in ('127.0.0.1','::1','localhost'):
        raise ValueError('开发包只能指向本机服务')
    if output_name is not None and not re.fullmatch(r'[A-Za-z0-9_-]+',output_name):
        raise ValueError('交付目录名称只能包含字母、数字、下划线或连字符')
    target=ROOT/'delivery'/(output_name or ('commercial-local' if development else 'commercial-production'))
    buyer=target/'买家端';seller=target/'卖家端'
    buyer.mkdir(parents=True,exist_ok=True);seller.mkdir(exist_ok=True)
    common=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onefile','--paths',str(ROOT),
            '--workpath',str(ROOT/'build'/'commercial'),'--specpath',str(ROOT/'build'/'commercial-specs')]
    # Python 3.15 abi3.abi3t wheels import the compatibility stub; the installed
    # PyInstaller misses its subdirectory despite source imports succeeding.
    if sys.platform=='win32' and sys.version_info[:2]>=(3,15):
        stub=Path(sys.base_prefix)/'abi3t-compat'/'python3t.dll'
        stable=Path(sys.base_prefix)/'python3.dll'
        if not stub.is_file() or not stable.is_file():
            raise RuntimeError('当前 Python 3.15 缺少 ABI 兼容 DLL，不能发布不可运行的程序')
        common+=['--add-binary',str(stub)+';.', '--add-binary',str(stable)+';.']
    jobs=[('buyer','阅卷工作台',ROOT/'tools/commercial_buyer_entry.py',buyer,True,
            ['--add-data',str(path)+';.', '--collect-all','cryptography']),
          ('server','授权服务',ROOT/'tools/license_server_entry.py',seller,False,
            ['--add-data',str(ROOT/'license_server/templates')+';license_server/templates',
             '--hidden-import','psycopg','--collect-all','cryptography']),
          ('seller','卖家控制台',ROOT/'tools/seller_console.py',seller,True,['--collect-all','cryptography'])]
    for component,name,entry,directory,windowed,extra in jobs:
        if components is not None and component not in components: continue
        command=common+['--name',name,'--distpath',str(directory)]+(['--windowed'] if windowed else [])+extra+[str(entry)]
        log=ROOT/'build'/('commercial-'+name+'.log')
        log.parent.mkdir(exist_ok=True)
        print('正在构建 '+name,flush=True)
        with log.open('w',encoding='utf8') as handle:
            result=subprocess.run(command,cwd=ROOT,stdout=handle,stderr=subprocess.STDOUT)
        if result.returncode: raise RuntimeError('打包失败，查看 '+str(log))
    (target/'环境说明.txt').write_text('本机开发演练包：仅本机联网授权，尚未部署公网服务。\n' if development else '正式授权地址：'+config['server_url']+'\n',encoding='utf8')
    docs=ROOT/'docs/commercial'
    if docs.exists():
        for file in docs.glob('*.md'): shutil.copy2(file,target/file.name)
    hashes={str(file.relative_to(target)):hashlib.sha256(file.read_bytes()).hexdigest() for file in target.rglob('*.exe')}
    (target/'SHA256SUMS.json').write_text(json.dumps(hashes,ensure_ascii=False,indent=2),encoding='utf8')
    print('构建完成：'+str(target))
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--config',required=True);parser.add_argument('--development',action='store_true')
    parser.add_argument('--components',nargs='+',choices=['buyer','server','seller'])
    parser.add_argument('--output-name')
    args=parser.parse_args();build(args.config,development=args.development,components=args.components,output_name=args.output_name)
