"""Server-rendered seller UI. Business changes go exclusively through LicenseStore."""
from __future__ import annotations

import hashlib
import hmac
import json
import ipaddress
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool

from .security import verify_password
from .store import LicenseError

_BODY_LIMIT = 16384
_SESSION_COOKIE = "license_admin_session"
_PREAUTH_COOKIE = "license_admin_preauth"
_SAFE_DETAILS = frozenset({"reason", "order_note", "license_id", "code_id", "machine_code",
                           "old_machine_code", "new_machine_code", "from_machine", "to_machine",
                           "old_code_id", "new_code_id", "plan_code", "price_cents",
                           "months", "blocked", "status", "expires_at", "username"})


def install_admin(app, store, settings):
    """Install one single-process admin session authority on a FastAPI app.

    Session state deliberately stays in memory: restarting logs administrators out.
    Multi-worker deployments require sticky routing or a shared session authority.
    """
    templates = Environment(loader=FileSystemLoader(Path(__file__).with_name("templates")),
                            autoescape=select_autoescape(("html",)))
    sessions = {}
    preauth = {}
    attempts = {}
    lock = threading.RLock()
    secret = str(settings.admin_session_secret).encode("utf-8")
    lifetime = int(getattr(settings, "admin_session_seconds", 1800))
    if not secret or lifetime <= 0 or not settings.admin_username or not settings.admin_password_hash:
        raise ValueError("Admin credentials, session secret and positive session lifetime are required")

    def digest(token):
        return hmac.new(secret, token.encode("utf-8"), hashlib.sha256).hexdigest()

    def prune(now):
        for collection in (sessions, preauth):
            for key in list(collection):
                if collection[key]["expires"] <= now:
                    del collection[key]
        for key in list(attempts):
            if attempts[key][0] + 300 <= now:
                del attempts[key]

    def cookie(response, name, value, seconds):
        response.set_cookie(name, value, max_age=seconds, path="/admin", secure=bool(settings.production),
                            httponly=True, samesite="strict")

    def clear_cookie(response, name):
        response.delete_cookie(name, path="/admin", secure=bool(settings.production), httponly=True, samesite="strict")

    def render(name, request, status=200, **context):
        return HTMLResponse(templates.get_template(name).render(request=request, **context), status_code=status)

    def session_for(request):
        token = request.cookies.get(_SESSION_COOKIE, "")
        if not token or len(token) > 256:
            return None
        with lock:
            prune(time.monotonic())
            return sessions.get(digest(token))

    def same_origin(request):
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            return False
        origin = request.headers.get("origin")
        if origin is None:
            return True  # A server-held CSRF token is still mandatory.
        # The embedded development browser can serialize its origin as opaque.
        # Accept only browser-supplied same-origin metadata on a literal loopback
        # HTTP connection in non-production mode. Cookie-bound CSRF remains mandatory.
        if origin in ('null','') and not settings.production:
            try:
                loopback_peer=request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
            except ValueError:
                loopback_peer=False
            return (request.headers.get('sec-fetch-site','').lower()=='same-origin'
                and request.url.scheme=='http' and request.url.hostname in ('127.0.0.1','localhost','::1')
                and loopback_peer)
        try:
            supplied = urlsplit(origin)
            expected = urlsplit(str(request.base_url))
            port = lambda value: value.port or (443 if value.scheme == "https" else 80)
            return (supplied.scheme, supplied.hostname, port(supplied)) == (expected.scheme, expected.hostname, port(expected)) and not supplied.username and not supplied.password and supplied.path in ("", "/") and not supplied.query and not supplied.fragment
        except ValueError:
            return False

    async def form_data(request):
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
            raise HTTPException(415, "请使用网页表单提交")
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > _BODY_LIMIT:
                raise HTTPException(413, "表单内容过长")
        try:
            pairs = parse_qsl(raw.decode("utf-8"), keep_blank_values=True, strict_parsing=True,
                              encoding="utf-8", errors="strict", max_num_fields=20)
            result = dict(pairs)
            if len(result) != len(pairs) or any(len(key) > 64 or len(value) > 4096 for key, value in pairs):
                raise ValueError()
            return result
        except (ValueError, UnicodeError):
            raise HTTPException(400, "表单格式无效") from None

    def check_csrf(request, form, state):
        supplied = form.get("csrf_token", "")
        if not state or not same_origin(request) or not supplied or not secrets.compare_digest(supplied.encode(), state["csrf"].encode()):
            raise HTTPException(403, "请求验证失败，请刷新页面重试")

    def detail_text(details):
        if isinstance(details, str):
            try:
                details = json.loads(details)
            except (ValueError, TypeError):
                return ""
        if not isinstance(details, dict):
            return ""
        safe = {key: value for key, value in details.items() if key in _SAFE_DETAILS and isinstance(value, (str, int, bool, type(None)))}
        return json.dumps(safe, ensure_ascii=False)

    def time_text(value):
        if value is None:
            return "永久"
        try:
            return datetime.fromtimestamp(int(value), timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError, OverflowError, OSError):
            return "—"

    templates.filters["localtime"] = time_text
    templates.filters["audit_details"] = detail_text

    async def dashboard_response(request, state, error="", status=200):
        # Only templates' explicit field projections reach the browser.
        try:
            plans = await run_in_threadpool(store.plans)
            licenses = await run_in_threadpool(store.licenses)
            codes = await run_in_threadpool(store.codes)
            audit = await run_in_threadpool(store.audit)
            return render("dashboard.html", request, status, csrf_token=state["csrf"], plans=plans,
                          licenses=licenses, codes=codes, audit=audit, error=error)
        except Exception:
            return render("message.html", request, 500, message="后台暂时不可用，请稍后重试")

    async def record_event(action):
        callback = getattr(store, "record_admin_event", None)
        if callback:
            await run_in_threadpool(callback, action)

    @app.middleware("http")
    async def admin_headers(request, call_next):
        response = await call_next(request)
        if request.url.path == "/admin" or request.url.path.startswith("/admin/"):
            response.headers.update({"Cache-Control": "no-store", "Pragma": "no-cache",
                "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
                "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
        return response

    @app.get("/admin/style.css", include_in_schema=False)
    async def stylesheet():
        return Response(Path(__file__).with_name("templates").joinpath("style.css").read_text(encoding="utf-8"), media_type="text/css")

    @app.get("/admin/login", include_in_schema=False)
    async def login_page(request: Request):
        if session_for(request):
            return RedirectResponse("/admin", status_code=303)
        now = time.monotonic()
        token, csrf_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with lock:
            prune(now)
            old = request.cookies.get(_PREAUTH_COOKIE, "")
            preauth.pop(digest(old), None)
            if len(preauth) >= 2048:
                preauth.pop(next(iter(preauth)))
            preauth[digest(token)] = {"csrf": csrf_token, "expires": now + 600}
        response = render("login.html", request, csrf_token=csrf_token, error="")
        cookie(response, _PREAUTH_COOKIE, token, 600)
        return response

    @app.post("/admin/login", include_in_schema=False)
    async def login(request: Request):
        form = await form_data(request)
        now = time.monotonic()
        token = request.cookies.get(_PREAUTH_COOKIE, "")
        with lock:
            prune(now)
            state = preauth.get(digest(token)) if len(token) <= 256 else None
            check_csrf(request, form, state)
            remote = request.client.host if request.client else "unknown"
            keys = (digest("ip:" + remote), "global")
            if any(attempts.get(key, (now, 0))[1] >= limit for key, limit in zip(keys, (5, 100))):
                response = render("login.html", request, 429, csrf_token=state["csrf"], error="登录尝试过多，请 5 分钟后重试")
                response.headers["Retry-After"] = "300"
                return response
            if len(attempts) > 4096:
                return render("message.html", request, 429, message="登录尝试过多，请稍后重试")
            for key in keys:
                started, count = attempts.get(key, (now, 0))
                attempts[key] = (started, count + 1)
        # Always verify a password, even when the username does not match.
        try:
            password_ok = await run_in_threadpool(verify_password, form.get("password", ""), settings.admin_password_hash)
        except (ValueError, TypeError):
            password_ok = False
        username_ok = secrets.compare_digest(form.get("username", "").encode(), settings.admin_username.encode())
        if not (password_ok and username_ok):
            return render("login.html", request, 401, csrf_token=state["csrf"], error="账号或密码错误")
        new_token, new_csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with lock:
            # A pre-authentication token can establish at most one session.
            if preauth.pop(digest(token), None) is not state:
                raise HTTPException(403, "请求验证失败，请刷新页面重试")
            previous = request.cookies.get(_SESSION_COOKIE, "")
            sessions.pop(digest(previous), None)
            if len(sessions) >= 1024:
                sessions.pop(next(iter(sessions)))
            sessions[digest(new_token)] = {"csrf": new_csrf, "expires": time.monotonic() + lifetime}
        await record_event("admin_login")
        response = RedirectResponse("/admin", status_code=303)
        cookie(response, _SESSION_COOKIE, new_token, lifetime)
        clear_cookie(response, _PREAUTH_COOKIE)
        return response

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    async def dashboard(request: Request):
        state = session_for(request)
        if not state:
            return RedirectResponse("/admin/login", status_code=303)
        return await dashboard_response(request, state)

    @app.post("/admin/logout", include_in_schema=False)
    async def logout(request: Request):
        state = session_for(request)
        form = await form_data(request)
        check_csrf(request, form, state)
        with lock:
            sessions.pop(digest(request.cookies.get(_SESSION_COOKIE, "")), None)
        await record_event("admin_logout")
        response = RedirectResponse("/admin/login", status_code=303)
        clear_cookie(response, _SESSION_COOKIE)
        return response

    async def action(request: Request):
        form = await form_data(request)
        state = session_for(request)
        if not state:
            return RedirectResponse("/admin/login", status_code=303)
        with lock:
            check_csrf(request, form, state)
            # Claim a rendered form once, before the first awaited mutation.
            # Refresh/retry must obtain a fresh form; it cannot mint another code.
            state["csrf"] = secrets.token_urlsafe(32)

        def required(key, maximum=256):
            value = form.get(key, "").strip()
            if not value or len(value) > maximum:
                raise ValueError("请完整填写表单，原因及机器码不能留空")
            return value

        def number(key, minimum, maximum):
            value = required(key, 12)
            if not value.isascii() or not value.isdecimal() or not minimum <= int(value) <= maximum:
                raise ValueError("金额或期限无效，请输入范围内的整数")
            return int(value)

        try:
            path = request.url.path.rstrip("/")
            params = request.path_params
            result = None
            if path.endswith("/issue"):
                note = form.get("order_note", "").strip()
                if len(note) > 256:
                    raise ValueError("订单备注最多 256 字")
                result = await run_in_threadpool(store.issue, required("machine_code"), required("plan_code", 64), note)
            elif "license_id" in params:
                license_id = int(params["license_id"])
                reason = required("reason", 256)
                if path.endswith("/status"):
                    if form.get("blocked") not in ("0", "1"):
                        raise ValueError("授权状态无效")
                    await run_in_threadpool(store.set_status, license_id, form["blocked"] == "1", reason)
                else:
                    result = await run_in_threadpool(store.rebind, license_id, required("machine_code"), reason)
            elif "code_id" in params:
                code_id = int(params["code_id"])
                reason = required("reason", 256)
                if path.endswith("/reissue"):
                    result = await run_in_threadpool(store.reissue, code_id, reason)
                else:
                    await run_in_threadpool(store.revoke_code, code_id, reason)
            else:
                price = number("price_cents", 0, 100000000)
                months = None if form.get("months", "").strip() == "" else number("months", 1, 120)
                await run_in_threadpool(store.update_plan, params["plan_code"], price, months)
            if result is not None:
                # Never save the returned code in session, redirect URL or history.
                return render("one_time.html", request, code=result["code"], csrf_token=state["csrf"])
            return RedirectResponse("/admin", status_code=303)
        except LicenseError as error:
            return await dashboard_response(request, state, str(error)[:240], 400)
        except ValueError as error:
            # Only our validation messages are suitable for display; store ValueErrors are not.
            message = str(error)
            allowed = ("请完整填写表单，原因及机器码不能留空", "金额或期限无效，请输入范围内的整数", "订单备注最多 256 字", "授权状态无效")
            return await dashboard_response(request, state, message if message in allowed else "表单内容无效", 400)
        except Exception:
            return render("message.html", request, 500, message="操作暂时失败，请返回后台检查结果后再试")

    for route in ("/admin/issue", "/admin/licenses/{license_id:int}/status", "/admin/licenses/{license_id:int}/rebind",
                  "/admin/codes/{code_id:int}/reissue", "/admin/codes/{code_id:int}/revoke", "/admin/plans/{plan_code}"):
        app.add_api_route(route, action, methods=["POST"], include_in_schema=False)
