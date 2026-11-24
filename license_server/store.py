"""Transactional license ledger; only code/session digests reach the database."""
from calendar import monthrange
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
import secrets
import threading
import time

import sqlalchemy as sa
from sqlalchemy.pool import StaticPool
from license_shared.protocol import ProtocolError, validate_machine, encode_key

BEIJING=timezone(timedelta(hours=8))


class LicenseError(ValueError):
    pass


def add_months(timestamp: int, months: int) -> int:
    current=datetime.fromtimestamp(timestamp,BEIJING)
    total=current.year*12+current.month-1+months
    year,month=divmod(total,12);month+=1
    return int(current.replace(year=year,month=month,day=min(current.day,monthrange(year,month)[1])).timestamp())


metadata=sa.MetaData()
schema=sa.Table('schema_version',metadata,sa.Column('version',sa.Integer,primary_key=True))
plans=sa.Table('plans',metadata,sa.Column('code',sa.String(32),primary_key=True),
    sa.Column('name',sa.String(64),nullable=False),sa.Column('price_cents',sa.Integer,nullable=False),
    sa.Column('months',sa.Integer),sa.Column('position',sa.Integer,nullable=False))
licenses=sa.Table('licenses',metadata,sa.Column('id',sa.Integer,primary_key=True),
    sa.Column('machine_code',sa.String(64),nullable=False,unique=True),
    sa.Column('plan_code',sa.String(32),nullable=False),sa.Column('expires_at',sa.BigInteger),
    sa.Column('blocked',sa.Boolean,nullable=False,default=False),sa.Column('session_digest',sa.String(64)),
    sa.Column('session_id',sa.String(64)),sa.Column('created_at',sa.BigInteger,nullable=False))
codes=sa.Table('activation_codes',metadata,sa.Column('id',sa.Integer,primary_key=True),
    sa.Column('digest',sa.String(64),nullable=False,unique=True),sa.Column('machine_code',sa.String(64),nullable=False),
    sa.Column('plan_code',sa.String(32),nullable=False),sa.Column('price_cents',sa.Integer,nullable=False),
    sa.Column('months',sa.Integer),sa.Column('status',sa.String(16),nullable=False),
    sa.Column('kind',sa.String(16),nullable=False),sa.Column('license_id',sa.Integer),
    sa.Column('order_note',sa.String(256),nullable=False),sa.Column('created_at',sa.BigInteger,nullable=False))
events=sa.Table('audit_events',metadata,sa.Column('id',sa.Integer,primary_key=True),
    sa.Column('action',sa.String(64),nullable=False),sa.Column('details',sa.Text,nullable=False),
    sa.Column('created_at',sa.BigInteger,nullable=False))


class LicenseStore:
    def __init__(self,database_url: str,pepper: str,clock=None):
        if not isinstance(pepper,str) or len(pepper)<32: raise ValueError('服务端摘要密钥至少需要 32 个字符')
        if database_url.startswith('postgresql://'):
            database_url=database_url.replace('postgresql://','postgresql+psycopg://',1)
        self.pepper=pepper.encode();self.clock=clock or time.time;self._lock=threading.RLock()
        options={}
        if database_url.startswith('sqlite'):
            options['connect_args']={'check_same_thread':False,'timeout':30}
            if ':memory:' in database_url: options['poolclass']=StaticPool
        self.engine=sa.create_engine(database_url,**options)
        if self.engine.dialect.name not in ('sqlite','postgresql'):
            self.engine.dispose();raise ValueError('只支持 SQLite 或 PostgreSQL')
        with self._tx() as conn:
            metadata.create_all(conn)
            versions=conn.execute(sa.select(schema.c.version)).scalars().all()
            if versions and versions!=[1]: raise ValueError('授权数据库版本不兼容，不能自动覆盖')
            if not versions: conn.execute(schema.insert().values(version=1))
            for pos,code,name,price,months in [(1,'monthly','月卡',1500,1),(2,'halfyear','半年卡',7000,6),(3,'permanent','永久卡',12000,None)]:
                if not conn.execute(sa.select(plans).where(plans.c.code==code)).first():
                    conn.execute(plans.insert().values(code=code,name=name,price_cents=price,months=months,position=pos))

    @contextmanager
    def _tx(self):
        # SQLite BEGIN IMMEDIATE locks before the read-then-write grant operation;
        # PostgreSQL transaction advisory lock serializes license writes across workers.
        with self._lock,self.engine.connect() as conn:
            try:
                if self.engine.dialect.name=='sqlite': conn.exec_driver_sql('BEGIN IMMEDIATE')
                else:
                    conn.begin();conn.execute(sa.text('SELECT pg_advisory_xact_lock(734927184)'))
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback();raise

    def close(self): self.engine.dispose()
    def _now(self): return int(self.clock())
    def _digest(self,kind,value): return hmac.new(self.pepper,(kind+':'+value).encode(),hashlib.sha256).hexdigest()

    def _machine(self,value):
        try: return validate_machine(value)
        except ProtocolError as exc: raise LicenseError(str(exc)) from None

    def _text(self,value,label,required=False):
        if not isinstance(value,str) or len(value)>256 or (required and not value.strip()):
            raise LicenseError(label+'无效，最长 256 个字符且必填内容不能为空')
        return value.strip()

    def _id(self,value):
        if type(value) is not int or value<1: raise LicenseError('记录编号无效')
        return value

    def _event(self,conn,action,**details):
        conn.execute(events.insert().values(action=action,details=json.dumps(details,ensure_ascii=False),created_at=self._now()))

    def _license(self,conn,machine):
        return conn.execute(sa.select(licenses).where(licenses.c.machine_code==machine)).mappings().first()

    def _by_id(self,conn,table,number):
        row=conn.execute(sa.select(table).where(table.c.id==self._id(number))).mappings().first()
        if row is None: raise LicenseError('记录不存在')
        return dict(row)

    def _new_code(self,conn,machine,plan,note='',kind='grant',license_id=None):
        code='AG-'+secrets.token_hex(24).upper()
        data=dict(digest=self._digest('code',code),machine_code=machine,plan_code=plan['code'],
                  price_cents=plan['price_cents'],months=plan['months'],status='unused',kind=kind,
                  license_id=license_id,order_note=note,created_at=self._now())
        result=conn.execute(codes.insert().values(**data))
        data.update(id=result.inserted_primary_key[0],code=code);data.pop('digest')
        return data

    def plans(self):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.select(plans).order_by(plans.c.position)).mappings()]

    def issue(self,machine_code,plan_code,order_note=''):
        machine=self._machine(machine_code);note=self._text(order_note,'订单备注')
        with self._tx() as conn:
            plan=conn.execute(sa.select(plans).where(plans.c.code==plan_code)).mappings().first()
            if not plan: raise LicenseError('套餐不存在')
            current=self._license(conn,machine)
            if current and current['blocked']: raise LicenseError('授权已停用，请先由管理员处理')
            issued=self._new_code(conn,machine,plan,note)
            self._event(conn,'issue',code_id=issued['id'],machine_code=machine,plan_code=plan_code)
            return issued

    def activate(self,machine_code,code):
        machine=self._machine(machine_code)
        if not isinstance(code,str) or not 20<=len(code.strip())<=128: raise LicenseError('激活失败，请核对机器码和激活码或联系卖家')
        with self._tx() as conn:
            row=conn.execute(sa.select(codes).where(codes.c.digest==self._digest('code',code.strip()))).mappings().first()
            if not row or row['machine_code']!=machine or row['status']=='revoked':
                raise LicenseError('激活失败，请核对机器码和激活码或联系卖家')
            current=self._license(conn,machine)
            if current and current['blocked']: raise LicenseError('授权已停用，请联系卖家')
            now=self._now()
            if row['status']=='used':
                if not current or current['id']!=row['license_id']: raise LicenseError('授权已变更，请联系卖家')
                if current['expires_at'] is not None and current['expires_at']<=now: raise LicenseError('授权已到期，请使用新的续费码')
                number=current['id']
            elif row['kind']=='transfer':
                if not current or current['id']!=row['license_id']: raise LicenseError('换绑授权无效，请联系卖家')
                if current['expires_at'] is not None and current['expires_at']<=now: raise LicenseError('授权已到期，请先续费')
                number=current['id']
            else:
                if current and current['expires_at'] is None and row['months'] is not None:
                    raise LicenseError('当前已是永久授权，无需兑换短期卡')
                base=max(now,current['expires_at']) if current and current['expires_at'] is not None else now
                expiry=add_months(base,row['months']) if row['months'] is not None else None
                if current:
                    number=current['id']
                    conn.execute(licenses.update().where(licenses.c.id==number).values(expires_at=expiry,plan_code=row['plan_code']))
                else:
                    result=conn.execute(licenses.insert().values(machine_code=machine,plan_code=row['plan_code'],
                        expires_at=expiry,blocked=False,created_at=now))
                    number=result.inserted_primary_key[0]
            # Replays/renewals on one device share a session generation. Otherwise
            # two successful concurrent replies can invalidate whichever is saved last.
            current_session=self._by_id(conn,licenses,number)
            session_id=current_session['session_id'] or secrets.token_hex(16)
            token=encode_key(hmac.new(self.pepper,('session-token:'+session_id).encode(),hashlib.sha256).digest())
            conn.execute(licenses.update().where(licenses.c.id==number).values(session_digest=self._digest('session',token),session_id=session_id))
            conn.execute(codes.update().where(codes.c.id==row['id']).values(status='used',license_id=number))
            self._event(conn,'activate',code_id=row['id'],license_id=number,machine_code=machine)
            return self._result(self._by_id(conn,licenses,number),token)

    def _result(self,row,token):
        return dict(active=True,license_id=row['id'],machine_code=row['machine_code'],plan_code=row['plan_code'],
                    expires_at=row['expires_at'],session_token=token,session_id=row['session_id'])

    def verify(self,machine_code,session_token):
        machine=self._machine(machine_code)
        if not isinstance(session_token,str) or not 20<=len(session_token)<=256: raise LicenseError('请重新激活软件')
        with self.engine.connect() as conn:
            row=self._license(conn,machine)
            digest=self._digest('session',session_token)
            if not row or not row['session_digest'] or not hmac.compare_digest(digest,row['session_digest']):
                raise LicenseError('授权会话无效，请重新激活')
            if row['blocked']: raise LicenseError('授权已停用，请联系卖家')
            if row['expires_at'] is not None and row['expires_at']<=self._now(): raise LicenseError('授权已到期，请续费')
            return self._result(row,session_token)

    def licenses(self):
        with self.engine.connect() as conn:
            return [{k:v for k,v in dict(r).items() if k not in ('session_digest','session_id')}
                    for r in conn.execute(sa.select(licenses).order_by(licenses.c.id.desc()).limit(500)).mappings()]

    def codes(self):
        with self.engine.connect() as conn:
            return [{k:v for k,v in dict(r).items() if k!='digest'}
                    for r in conn.execute(sa.select(codes).order_by(codes.c.id.desc()).limit(500)).mappings()]

    def audit(self):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.select(events).order_by(events.c.id.desc()).limit(500)).mappings()]

    def record_admin_event(self,action,**details):
        with self._tx() as conn: self._event(conn,action,**details)

    def set_status(self,license_id,blocked,reason):
        reason=self._text(reason,'操作原因',True)
        if type(blocked) is not bool: raise LicenseError('停用状态无效')
        with self._tx() as conn:
            row=self._by_id(conn,licenses,license_id)
            conn.execute(licenses.update().where(licenses.c.id==row['id']).values(blocked=blocked,session_digest=None,session_id=None))
            self._event(conn,'block' if blocked else 'restore',license_id=license_id,reason=reason)

    def rebind(self,license_id,machine_code,reason):
        machine=self._machine(machine_code);reason=self._text(reason,'换绑原因',True)
        with self._tx() as conn:
            row=self._by_id(conn,licenses,license_id)
            if row['blocked']: raise LicenseError('停用授权不可换绑')
            if row['machine_code']==machine or self._license(conn,machine): raise LicenseError('目标设备已存在授权或与原设备相同')
            old=row['machine_code']
            conn.execute(codes.update().where(codes.c.machine_code==old).values(status='revoked'))
            conn.execute(licenses.update().where(licenses.c.id==license_id).values(machine_code=machine,session_digest=None,session_id=None))
            transfer=self._new_code(conn,machine,dict(code=row['plan_code'],months=0,price_cents=0),kind='transfer',license_id=license_id)
            self._event(conn,'rebind',license_id=license_id,from_machine=old,to_machine=machine,reason=reason)
            return transfer

    def reissue(self,code_id,reason):
        reason=self._text(reason,'补发原因',True)
        with self._tx() as conn:
            row=self._by_id(conn,codes,code_id)
            if row['status']!='unused': raise LicenseError('仅未使用且未撤销的激活码可以补发')
            conn.execute(codes.update().where(codes.c.id==code_id).values(status='revoked'))
            new=self._new_code(conn,row['machine_code'],dict(code=row['plan_code'],price_cents=row['price_cents'],months=row['months']),
                row['order_note'],row['kind'],row['license_id'])
            self._event(conn,'reissue',old_code_id=code_id,new_code_id=new['id'],reason=reason)
            return new

    def revoke_code(self,code_id,reason):
        reason=self._text(reason,'撤销原因',True)
        with self._tx() as conn:
            row=self._by_id(conn,codes,code_id)
            if row['status']!='unused': raise LicenseError('已使用的激活码请通过停用授权办理')
            conn.execute(codes.update().where(codes.c.id==code_id).values(status='revoked'))
            self._event(conn,'revoke_code',code_id=code_id,reason=reason)

    def update_plan(self,plan_code,price_cents,months):
        if type(price_cents) is not int or not 0<=price_cents<=100000000:
            raise LicenseError('价格必须为非负整数分，最高一百万元')
        if plan_code=='permanent':
            if months is not None: raise LicenseError('永久卡的时长必须为空')
        elif type(months) is not int or not 1<=months<=120: raise LicenseError('月数必须为 1–120 的整数')
        with self._tx() as conn:
            plan=conn.execute(sa.select(plans).where(plans.c.code==plan_code)).mappings().first()
            if not plan: raise LicenseError('套餐不存在')
            conn.execute(plans.update().where(plans.c.code==plan_code).values(price_cents=price_cents,months=months))
            self._event(conn,'update_plan',plan_code=plan_code,price_cents=price_cents,months=months)
