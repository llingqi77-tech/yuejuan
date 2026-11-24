"""Strict signed replies. No private material or server configuration lives here."""
import base64
import binascii
import json
import re
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

PRODUCT_ID = 'ai-grading-workstation'
VERSION = 1


class ProtocolError(ValueError):
    pass


def encode_key(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


def decode_key(value: str) -> bytes:
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,512}',value):
        raise ProtocolError('授权签名格式无效')
    try:
        return base64.b64decode(value+'='*((-len(value))%4),altchars=b'-_',validate=True)
    except (ValueError,binascii.Error):
        raise ProtocolError('授权签名格式无效') from None


def canonical(payload: dict) -> bytes:
    return json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8')


def sign_payload(private_key_b64: str, payload: dict) -> dict:
    message=canonical(payload)
    key=Ed25519PrivateKey.from_private_bytes(decode_key(private_key_b64))
    return {'payload':json.loads(message),'signature':encode_key(key.sign(message))}


def validate_machine(value: str) -> str:
    if not isinstance(value,str) or not re.fullmatch(r'[A-F0-9]{64}',value):
        raise ProtocolError('机器码格式无效，请从客户端复制完整机器码')
    return value


def validate_nonce(value: str) -> str:
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}',value):
        raise ProtocolError('授权请求标识无效')
    return value


def verify_payload(public_key_b64: str, envelope: dict, *, machine_code: str, nonce: str, now=None) -> dict:
    try:
        if not isinstance(envelope,dict) or set(envelope)!={'payload','signature'}:
            raise ValueError
        p=envelope['payload']
        if not isinstance(p,dict): raise ValueError
        key=Ed25519PublicKey.from_public_bytes(decode_key(public_key_b64))
        key.verify(decode_key(envelope['signature']),canonical(p))
        if (p.get('product')!=PRODUCT_ID or type(p.get('version')) is not int or p['version']!=VERSION
                or p.get('machine_code')!=validate_machine(machine_code) or p.get('nonce')!=validate_nonce(nonce)):
            raise ValueError
        if type(p.get('active')) is not bool: raise ValueError
        start,end=p['server_time'],p['valid_until']
        if type(start) is not int or type(end) is not int or not 0<end-start<=300: raise ValueError
        if now is not None and not start-30<=now<end: raise ValueError
        expiry=p['expires_at']
        if expiry is not None and (type(expiry) is not int or expiry<=start): raise ValueError
        if p.get('plan_code') not in ('monthly','halfyear','permanent'): raise ValueError
        if p['plan_code']=='permanent' and expiry is not None: raise ValueError
        if p['plan_code']!='permanent' and expiry is None: raise ValueError
        if type(p.get('license_id')) is not int or p['license_id']<1: raise ValueError
        if not isinstance(p.get('session_token'),str) or not 20<=len(p['session_token'])<=256: raise ValueError
        if not isinstance(p.get('session_id'),str) or not 1<=len(p['session_id'])<=128: raise ValueError
        return p
    except (InvalidSignature,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        raise ProtocolError('授权回复无效，请检查网络或联系卖家') from None
