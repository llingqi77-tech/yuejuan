"""Explicit durable configuration; never mint replacement signing keys on startup."""
from dataclasses import dataclass
import json
from pathlib import Path
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from license_shared.protocol import decode_key, encode_key


@dataclass(frozen=True)
class Settings:
    database_url: str
    pepper: str
    signing_private_key: str
    public_key: str
    admin_username: str
    admin_password_hash: str
    admin_session_secret: str
    public_origin: str='http://127.0.0.1:8765'
    production: bool=False
    admin_session_seconds: int=1800

    def validate(self):
        parsed=urlsplit(self.public_origin)
        if (parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username
                or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment):
            raise ValueError('授权服务公开地址必须是无路径的 HTTP/HTTPS origin')
        if self.production:
            if parsed.scheme!='https' or parsed.hostname in ('127.0.0.1','localhost','::1'):
                raise ValueError('正式部署必须配置真实 HTTPS 地址')
            if not self.database_url.startswith(('postgresql://','postgresql+psycopg://')):
                raise ValueError('正式部署必须使用 PostgreSQL 数据库')
        elif parsed.hostname not in ('127.0.0.1','localhost','::1'):
            raise ValueError('开发配置仅允许回环地址')
        key=Ed25519PrivateKey.from_private_bytes(decode_key(self.signing_private_key))
        if encode_key(key.public_key().public_bytes_raw())!=self.public_key:
            raise ValueError('服务端签名密钥和公开验证密钥不匹配')
        if len(self.pepper)<32 or len(self.admin_session_secret)<32:
            raise ValueError('服务端密钥不足 32 字符')
        if not self.admin_username.strip() or not self.admin_password_hash.startswith('scrypt$'):
            raise ValueError('需要明确配置管理员账号和密码哈希')
        if type(self.admin_session_seconds) is not int or not 300<=self.admin_session_seconds<=86400:
            raise ValueError('管理员会话有效期无效')
        return self

    @classmethod
    def from_file(cls,path):
        try:
            result=cls(**json.loads(Path(path).read_text(encoding='utf8')))
        except (OSError,ValueError,TypeError):
            raise ValueError('无法读取授权服务配置，请先运行初始化工具；不要删除原密钥文件') from None
        return result.validate()
