"""Fail-closed online authorization, with pinned trust and Windows DPAPI storage.

The last verified payload is display information only. Protected operations must
call require_active(), which always checks the server again.
"""

from __future__ import annotations

import base64
from copy import deepcopy
import ctypes
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

import requests

from license_shared.protocol import PRODUCT_ID, VERSION, verify_payload


class LicenseDenied(RuntimeError):
    """Authorization could not be established; no protected work may proceed."""


_MAX_REPLY = 65536
_MAX_ELAPSED = 15


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("nonfinite JSON number")


def _json(data):
    return json.loads(data, object_pairs_hook=_pairs, parse_constant=_invalid_constant)


def _dpapi(data: bytes, *, decrypt: bool = False) -> bytes:
    """Use only OS encryption; never import the grading engine or fall back."""
    if os.name != "nt":
        raise LicenseDenied("授权凭据需要 Windows DPAPI 保护。")

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Blob)]
    function.restype = ctypes.c_int
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise LicenseDenied("Windows 授权凭据保护失败，请使用原 Windows 账户。")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


def _atomic_bytes(path: Path, data: bytes):
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=path.name + ".", suffix=".tmp",
                dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def machine_code() -> str:
    """Hash the installation identity in our product namespace, never randomize."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            guid, value_type = winreg.QueryValueEx(key, "MachineGuid")
        if value_type != winreg.REG_SZ or not isinstance(guid, str) or not guid.strip():
            raise ValueError
        return hashlib.sha256((PRODUCT_ID + "\0" + guid.strip().lower()).encode("utf-8")).hexdigest().upper()
    except (ImportError, OSError, ValueError):
        raise LicenseDenied("无法读取 Windows 安装标识，请联系卖家处理机器绑定。") from None


def _base_url(value, allow_loopback):
    try:
        if not isinstance(value, str) or not value or re.search(r"[\s\\\x00-\x1f\x7f]", value):
            raise ValueError
        if "?" in value or "#" in value or type(allow_loopback) is not bool:
            raise ValueError
        parsed = urlsplit(value)
        host = parsed.hostname
        if not host or parsed.username is not None or parsed.password is not None:
            raise ValueError
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
        loopback = host.lower() == "localhost"
        if not loopback:
            try:
                loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                pass
        if parsed.scheme != "https" and not (parsed.scheme == "http" and allow_loopback and loopback):
            raise ValueError
        return value.rstrip("/")
    except (ValueError, TypeError):
        raise LicenseDenied("授权服务地址无效；正式服务必须使用 HTTPS。") from None


def _store_dir():
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    return (Path(root) if root else Path.home() / "AppData" / "Local") / "AIGradingCommercial" / "licensing"


class LicenseClient:
    def __init__(self, base_url, public_key, store_dir, *, machine_code=None,
                 session=None, allow_loopback=False):
        self.base_url = _base_url(base_url, allow_loopback)
        try:
            if not isinstance(public_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", public_key):
                raise ValueError
            decoded = base64.b64decode(public_key + "=" * (-len(public_key) % 4), altchars=b"-_", validate=True)
            if len(decoded) != 32:
                raise ValueError
        except (ValueError, TypeError):
            raise LicenseDenied("缺少有效的固定授权公钥。") from None
        self.public_key = public_key
        self.machine_code = machine_code if machine_code is not None else globals()["machine_code"]()
        if not isinstance(self.machine_code, str) or not re.fullmatch(r"[A-F0-9]{64}", self.machine_code):
            raise LicenseDenied("机器码无效。")
        self.store_dir = Path(store_dir)
        self._credential = self.store_dir / "session.dat"
        self._http = session if session is not None else requests.Session()
        self._http.trust_env = False  # Disable netrc, environment proxies and CA overrides.
        self._http.auth = None
        self._http.verify = True
        self._http.headers.pop("Authorization", None)
        self._http.headers.pop("Proxy-Authorization", None)
        self._lock = threading.RLock()
        self._payload = None
        self._token = None
        self.credential_error = None
        try:
            if self._credential.exists():
                with self._credential.open("rb") as handle:
                    encrypted = handle.read(_MAX_REPLY + 1)
                if not encrypted or len(encrypted) > _MAX_REPLY:
                    raise ValueError
                self._token = _dpapi(encrypted, decrypt=True).decode("utf-8")
                if not self._token or len(self._token) > 4096:
                    raise ValueError
        except (OSError, ValueError, UnicodeError, LicenseDenied):
            # Keep corrupted data untouched and authorization denied, while allowing
            # an explicit fresh activation to atomically replace the unusable cache.
            self._token = None
            self.credential_error = "无法读取本机授权凭据，请在原 Windows 账户下重新激活。"

    @classmethod
    def from_config(cls, path=None, store_dir=None):
        return from_config(path, store_dir)

    @property
    def session(self):
        with self._lock:
            return deepcopy(self._payload)

    def _request(self, endpoint, credentials):
        self._payload = None
        nonce = secrets.token_urlsafe(32)
        request = dict(product=PRODUCT_ID, version=VERSION, machine_code=self.machine_code,
                       nonce=nonce, **credentials)
        response = None
        started = time.monotonic()
        try:
            response = self._http.post(self.base_url + endpoint, json=request,
                timeout=(3, 8), allow_redirects=False, stream=True)
            if time.monotonic() - started > _MAX_ELAPSED:
                raise ValueError
            if response.status_code != 200:
                raise ValueError
            media = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if media != "application/json":
                raise ValueError
            declared = response.headers.get("Content-Length")
            if declared is not None and (not declared.isdecimal() or int(declared) > _MAX_REPLY):
                raise ValueError
            data = bytearray()
            # Small bounded replies: inspect every byte so a slow-drip response
            # cannot hide an exceeded deadline behind a buffered 4 KiB read.
            for chunk in response.iter_content(chunk_size=1):
                if time.monotonic() - started > _MAX_ELAPSED or len(data) + len(chunk) > _MAX_REPLY:
                    raise ValueError
                data.extend(chunk)
            envelope = _json(data.decode("utf-8"))
            payload = verify_payload(self.public_key, envelope, machine_code=self.machine_code,
                                     nonce=nonce, now=None)
            # Server time and the signed active flag are authoritative, never PC time.
            if time.monotonic() - started > _MAX_ELAPSED or payload.get("active") is not True:
                raise ValueError
            token = payload.get("session_token")
            if not isinstance(token, str) or not token or len(token) > 4096:
                raise ValueError
            return payload
        except Exception:
            # Neither transport errors nor protocol errors may expose submitted secrets.
            raise LicenseDenied("联网授权验证失败，请检查网络或联系卖家。") from None
        finally:
            if response is not None:
                response.close()

    def activate(self, code) -> dict:
        with self._lock:
            self._payload = None
            if not isinstance(code, str) or not code.strip() or len(code) > 4096:
                raise LicenseDenied("请输入有效激活码。")
            payload = self._request("/api/v1/activate", {"code": code.strip()})
            try:
                encrypted = _dpapi(payload["session_token"].encode("utf-8"))
                _atomic_bytes(self._credential, encrypted)
            except Exception:
                raise LicenseDenied("授权凭据加密保存失败，请检查 Windows 账户和目录权限。") from None
            self._token = payload["session_token"]
            self.credential_error = None
            self._payload = deepcopy(payload)
            return deepcopy(payload)

    def check(self) -> dict:
        with self._lock:
            self._payload = None
            if not self._token:
                raise LicenseDenied("请先激活本机授权。")
            payload = self._request("/api/v1/check", {"session_token": self._token})
            if payload["session_token"] != self._token:
                raise LicenseDenied("授权会话不匹配，请重新激活。")
            self._payload = deepcopy(payload)
            return deepcopy(payload)

    def require_active(self) -> dict:
        return self.check()


def from_config(path=None, store_dir=None) -> LicenseClient:
    """Read the shipped trust root, independent of working directory or user state."""
    if path is None:
        root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
        path = root / "client_config.json"
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(_MAX_REPLY + 1)
        if len(data) > _MAX_REPLY:
            raise ValueError
        config = _json(data.decode("utf-8"))
        if not isinstance(config, dict) or not {"server_url", "public_key"} <= config.keys():
            raise ValueError
        allow = config.get("allow_loopback", False)
        if type(allow) is not bool:
            raise ValueError
    except (OSError, ValueError, TypeError):
        raise LicenseDenied("授权配置缺失或无效，请安装包含固定公钥的客户端配置。") from None
    return LicenseClient(config["server_url"], config["public_key"],
                         _store_dir() if store_dir is None else store_dir, allow_loopback=allow)
