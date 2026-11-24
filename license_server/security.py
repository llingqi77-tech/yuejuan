"""Passwords and digests: bounded scrypt, per-password salt, timing-safe compare."""
import hashlib
import hmac
import secrets


def hash_password(password: str) -> str:
    if not isinstance(password,str) or not 12<=len(password)<=256:
        raise ValueError('管理员密码需要 12–256 个字符')
    salt=secrets.token_hex(16)
    digest=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1,dklen=32)
    return 'scrypt$'+salt+'$'+digest.hex()


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm,salt,digest=encoded.split('$')
        if algorithm!='scrypt' or len(salt)!=32 or len(digest)!=64 or not isinstance(password,str) or len(password)>256:
            return False
        expected=bytes.fromhex(digest)
        got=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1,dklen=32)
        return hmac.compare_digest(expected,got)
    except (ValueError,AttributeError,TypeError):
        return False
