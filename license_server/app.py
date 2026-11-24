"""Bounded, product-specific online checks; management is a separate authenticated surface."""
from collections import defaultdict, deque
import threading
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from starlette.middleware.trustedhost import TrustedHostMiddleware

from license_shared.protocol import PRODUCT_ID,VERSION,validate_machine,validate_nonce,sign_payload,ProtocolError
from .store import LicenseStore,LicenseError


class _BaseRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    product: str=Field(min_length=1,max_length=64)
    version: StrictInt
    machine_code: str=Field(min_length=64,max_length=64)
    nonce: str=Field(min_length=16,max_length=128)


class ActivateRequest(_BaseRequest):
    code: str=Field(min_length=20,max_length=128)


class CheckRequest(_BaseRequest):
    session_token: str=Field(min_length=20,max_length=256)


class RateLimit:
    def __init__(self): self.rows=defaultdict(deque);self.lock=threading.Lock()
    def allow(self,key,limit,window=60):
        now=time.monotonic()
        with self.lock:
            if len(self.rows)>5000:
                self.rows={k:v for k,v in self.rows.items() if v and v[-1]>now-window}
                self.rows=defaultdict(deque,self.rows)
            queue=self.rows[key]
            while queue and queue[0]<=now-window: queue.popleft()
            if len(queue)>=limit: return False
            queue.append(now);return True


def create_app(settings,store=None):
    settings.validate()
    app=FastAPI(title='阅卷工作台授权服务',docs_url=None,redoc_url=None,openapi_url=None)
    app.state.settings=settings
    app.state.store=store or LicenseStore(settings.database_url,settings.pepper)
    limiter=RateLimit()
    hostname=urlsplit(settings.public_origin).hostname
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=[hostname] if settings.production else ['127.0.0.1','localhost','::1','testserver'])

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request,exc):
        # Pydantic errors include original inputs; never echo a code or accidental key.
        return JSONResponse({'detail':'请求字段无效，请使用匹配版本的客户端'},status_code=422)

    @app.middleware('http')
    async def bounds(request,call_next):
        if request.method in ('POST','PUT','PATCH'):
            try:
                size=int(request.headers.get('content-length','0'))
                if size<0: raise ValueError
            except ValueError: return JSONResponse({'detail':'请求大小无效'},status_code=400)
            if size>8192: return JSONResponse({'detail':'请求内容过大'},status_code=413)
            # Read no more than 8193 bytes even if transfer is chunked/missing length.
            data=bytearray()
            async for chunk in request.stream():
                data.extend(chunk)
                if len(data)>8192: return JSONResponse({'detail':'请求内容过大'},status_code=413)
            request._body=bytes(data)
        if settings.production and request.url.scheme!='https':
            return JSONResponse({'detail':'正式服务要求 HTTPS'},status_code=400)
        response=await call_next(request)
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'})
        if settings.production: response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.get('/health')
    def health(): return {'status':'ok','product':PRODUCT_ID,'version':VERSION,'mode':'production' if settings.production else 'local-development'}

    def execute(request,body,activate):
        try:
            if body.product!=PRODUCT_ID or body.version!=VERSION:
                return JSONResponse({'detail':'客户端产品或协议版本不匹配'},status_code=422)
            validate_machine(body.machine_code);validate_nonce(body.nonce)
            ip=request.client.host if request.client else 'unknown'
            endpoint='activate' if activate else 'check'
            if not limiter.allow((endpoint,ip),20 if activate else 240):
                return JSONResponse({'detail':'请求过于频繁，请稍后重试'},status_code=429,headers={'Retry-After':'60'})
            store=app.state.store
            result=store.activate(body.machine_code,body.code) if activate else store.verify(body.machine_code,body.session_token)
            now=int(store.clock())
            result.update(product=PRODUCT_ID,version=VERSION,nonce=body.nonce,server_time=now,valid_until=now+300)
            return sign_payload(settings.signing_private_key,result)
        except ProtocolError:
            return JSONResponse({'detail':'请求字段无效'},status_code=422)
        except LicenseError as exc:
            return JSONResponse({'detail':str(exc)},status_code=403)

    @app.post('/api/v1/activate')
    def activate(body:ActivateRequest,request:Request): return execute(request,body,True)

    @app.post('/api/v1/check')
    def check(body:CheckRequest,request:Request): return execute(request,body,False)

    from .admin import install_admin
    install_admin(app,app.state.store,settings)
    return app
