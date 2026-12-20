"""Authenticated, same-origin Telegram garage. No admin, payment or media endpoints.
Uses the existing persistent SQLite database and no additional hosting service.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
import tempfile
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from aiohttp import web
import advanced
import extras
import garage_tools

STATIC = Path(__file__).resolve().parent / "webapp"
MAX_AGE = 3600
MAX_KM = 3_000_000
log = logging.getLogger(__name__)


def app_url():
    value=(os.getenv("AUTODOCTOR_MINIAPP_URL") or os.getenv("APP_URL") or "").strip().rstrip("/")
    try:
        split=urlsplit(value)
        if split.scheme=="https" and split.hostname and not (split.username or split.password or split.port or split.path or split.query or split.fragment):
            return value+"/app"
    except ValueError:
        pass
    return ""


def validate_init_data(raw,token,now=None):
    """Telegram HMAC validation (all received fields except hash), max one hour."""
    if not isinstance(raw,str) or not 1<=len(raw)<=8192:
        raise ValueError("auth")
    if len(token)<8:
        raise ValueError("auth")
    pairs=parse_qsl(raw,keep_blank_values=True,strict_parsing=True,max_num_fields=24,encoding="utf-8",errors="strict")
    data=dict(pairs)
    if len(data)!=len(pairs) or any(not re.fullmatch(r"[a-zA-Z0-9_]{1,64}",key) or "\n" in value or "\r" in value for key,value in pairs):
        raise ValueError("auth")
    received=data.pop("hash","")
    if not re.fullmatch(r"[0-9a-f]{64}",received):
        raise ValueError("auth")
    check="\n".join(f"{key}={value}" for key,value in sorted(data.items()))
    secret=hmac.digest(b"WebAppData",token.encode(),"sha256")
    expected=hmac.new(secret,check.encode(),"sha256").hexdigest()
    if not hmac.compare_digest(received,expected):
        raise ValueError("auth")
    now=int(time.time()) if now is None else int(now)
    if not re.fullmatch(r"[0-9]{1,12}",data.get("auth_date","")):
        raise ValueError("auth")
    stamp=int(data["auth_date"])
    if not -30<=now-stamp<=MAX_AGE:
        raise ValueError("expired")
    user=json.loads(data.get("user",""))
    if not isinstance(user,dict) or type(user.get("id")) is not int or not 0<user["id"]<2**52 or user.get("is_bot") or data.get("chat_type") in {"group","supergroup","channel"}:
        raise ValueError("auth")
    return user["id"]


def init(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS miniapp_ops(
      uid INTEGER NOT NULL, op_id TEXT NOT NULL, action TEXT NOT NULL,
      car_id INTEGER NOT NULL, created INTEGER NOT NULL, payload_hash TEXT, PRIMARY KEY(uid,op_id));
    CREATE INDEX IF NOT EXISTS miniapp_ops_created ON miniapp_ops(created);
    CREATE TABLE IF NOT EXISTS miniapp_mileage(
      uid INTEGER NOT NULL, car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,
      day TEXT NOT NULL, km INTEGER NOT NULL CHECK(km BETWEEN 0 AND 3000000),
      PRIMARY KEY(uid,car_id,day));
    CREATE INDEX IF NOT EXISTS miniapp_service_date ON service_records(user_id,car_id,date);
    CREATE INDEX IF NOT EXISTS miniapp_diagnostic_date ON diagnostics(user_id,car_id,created_at);
    CREATE INDEX IF NOT EXISTS miniapp_fuel_date ON fuel_records(uid,car_id,created);
    """)
    garage_tools.init(conn)
    # Existing operation receipts remain valid and no user data is rewritten.
    if "payload_hash" not in {row[1] for row in conn.execute("PRAGMA table_info(miniapp_ops)")}:
        conn.execute("ALTER TABLE miniapp_ops ADD COLUMN payload_hash TEXT")


def text_field(value,max_len,required=False):
    if not isinstance(value,str):
        raise ValueError("Проверь текстовые поля.")
    value=value.strip()
    if len(value)>max_len or (required and not value) or any(ord(ch)<32 and ch not in "\r\n\t" for ch in value):
        raise ValueError("Проверь длину заполненных полей.")
    return value


def int_field(value,required=False):
    if value in ("",None) and not required:
        return None
    if isinstance(value,bool) or not isinstance(value,(int,str)) or not re.fullmatch(r"[0-9]{1,7}",str(value)):
        raise ValueError("Пробег — целое число в километрах.")
    number=int(value)
    if not 0<=number<=MAX_KM:
        raise ValueError("Проверь пробег.")
    return number


def date_field(value,future=False):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
        raise ValueError("Укажи действительную дату.")
    try:
        date=datetime.strptime(value,"%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Укажи действительную дату.") from None
    today=datetime.now(timezone.utc).date()
    if (future and (date<today or date>today+timedelta(days=365*20))) or (not future and (date>today or date.year<1950)):
        raise ValueError("Проверь дату.")
    return date.isoformat()


def short(value,n=150):
    return str(value or "")[:n]


def mileage(value):
    if value is None or isinstance(value,bool):
        return None
    raw=str(value).strip()
    if not re.fullmatch(r"(?:[0-9]{1,7}|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,2})",raw):
        return None
    km=int(re.sub(r"[ \u00a0\u202f]","",raw))
    return km if 0<=km<=MAX_KM else None


def mileage_points(conn,uid,cid):
    by_day=dict(advanced.mileage_history(conn,uid,cid))
    rows=conn.execute("SELECT day,km FROM miniapp_mileage WHERE uid=? AND car_id=? ORDER BY day DESC LIMIT 6",(uid,cid))
    for day,km in rows:
        by_day[day]=max(km,by_day.get(day,0))
    return sorted(by_day.items())[-6:]


def plans(conn,uid,cid):
    return conn.execute("""SELECT title,due,km,source,task_id FROM (
        SELECT m.title,m.due,m.km,'l' source,m.car_id task_id FROM maintenance m JOIN cars c ON m.car_id=c.id
         WHERE c.user_id=? AND c.id=? AND coalesce(m.notified,0)<2
        UNION ALL SELECT m.title,m.due,m.km,'n',m.id FROM maintenance_tasks m JOIN cars c ON m.car_id=c.id
         WHERE c.user_id=? AND c.id=? AND m.completed=0
        ) ORDER BY coalesce(due,'9999-12-31'),coalesce(km,3000001) LIMIT 20""",(uid,cid,uid,cid)).fetchall()


def snapshot(conn,uid,requested=None,car_limit=None):
    # Every query scopes by the verified UID. Never return file paths, IDs of other
    # users, bot credentials, raw payment records, support messages or VIN.
    rows=conn.execute("""SELECT c.*,s.selected_car_id,EXISTS(SELECT 1 FROM garage_photos p WHERE p.uid=c.user_id AND p.car_id=c.id) has_photo FROM cars c
        LEFT JOIN user_settings s ON s.user_id=c.user_id
        WHERE c.user_id=? ORDER BY c.id DESC LIMIT 50""",(uid,)).fetchall()
    cars=[dict(id=r["id"],name=short(r["name"]),make=short(r["make"]),model=short(r["model"]),
        year=short(r["year"],4),engine=short(r["engine"],100),mileage=mileage(r["mileage"]),hasPhoto=bool(r["has_photo"])) for r in rows]
    selected=next((r for r in rows if r["id"]==r["selected_car_id"]),rows[0] if rows else None)
    if requested is not None:
        selected=next((r for r in rows if r["id"]==requested),None)
    # Limits come from the same subscription-aware policy as the chat, never the client.
    maximum=car_limit(uid) if car_limit else None
    if not selected:
        return {"cars":cars,"selected":None,"carLimit":maximum,"today":datetime.now(timezone.utc).date().isoformat()}
    cid=selected["id"]
    months,costs=advanced.cost_history(conn,uid,cid)
    history=conn.execute("""SELECT kind,stamp,title,detail,amount,currency,km FROM (
        SELECT 'service' kind,date stamp,title,details detail,cost_minor amount,currency,mileage km,id
        FROM service_records WHERE user_id=? AND car_id=?
        UNION ALL SELECT 'diag',created_at,coalesce(symptoms,''),analysis,NULL,NULL,NULL,id
        FROM diagnostics WHERE user_id=? AND car_id=?
        UNION ALL SELECT 'fuel',created,'Заправка',CASE WHEN full=1 THEN 'Полный бак' ELSE 'Частичная заправка' END || ' · ' || (ml/1000.0) || ' л',cost_minor,currency,km,id
        FROM fuel_records WHERE uid=? AND car_id=?) ORDER BY stamp DESC,kind,id DESC LIMIT 24""",(uid,cid,uid,cid,uid,cid)).fetchall()
    fuel=extras.fuel_summary(conn,uid,cid)
    counts=conn.execute("""SELECT
         (SELECT COUNT(*) FROM service_records WHERE user_id=? AND car_id=?),
         (SELECT COUNT(*) FROM diagnostics WHERE user_id=? AND car_id=?)""",(uid,cid,uid,cid)).fetchone()
    total={currency:[{"month":month,"service":v.get((month,"service"),0),"fuel":v.get((month,"fuel"),0)} for month in months] for currency,v in costs.items()}
    return {"cars":cars,"selected":cid,"carLimit":maximum,"today":datetime.now(timezone.utc).date().isoformat(),"stats":{"costs":total,"fuelCount":fuel["count"],"consumption":fuel["consumption"],
        "mileage":mileage_points(conn,uid,cid),"fuelCycles":advanced.fuel_cycles(conn,uid,cid),
        "serviceCount":counts[0],"diagCount":counts[1]},
        "history":[{"kind":k,"date":short(stamp,10),"title":short(title,200),"detail":short(re.sub(r"</?(?:b|i|code)>","",str(detail or "")),2200),
                    "amount":amount,"currency":currency,"mileage":mileage(km)} for k,stamp,title,detail,amount,currency,km in history],
        "plans":[{"title":short(title,100),"date":due,"mileage":km,"source":source,"id":task_id} for title,due,km,source,task_id in plans(conn,uid,cid)]}


def car_fields(data):
    fields={key:" ".join(text_field(data.get(key,""),120,key=="name").split()) for key in ("name","make","model","engine")}
    year=text_field(data.get("year",""),4)
    if year and (not re.fullmatch(r"[0-9]{4}",year) or not 1950<=int(year)<=datetime.now(timezone.utc).year+1):
        raise ValueError("Укажи корректный год выпуска.")
    fields["year"]=year
    return fields


def receipt(conn,uid,data,action,cid,fields):
    op=data.get("operation")
    if not isinstance(op,str) or not re.fullmatch(r"[0-9a-f]{32}",op):
        raise ValueError("Повтори действие через форму.")
    fingerprint=hashlib.sha256(json.dumps({key:data.get(key,"") for key in fields},sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()
    previous=conn.execute("SELECT action,car_id,payload_hash FROM miniapp_ops WHERE uid=? AND op_id=?",(uid,op)).fetchone()
    if previous:
        if previous[0]!=action or (cid is not None and previous[1]!=cid) or (previous[2] is not None and not hmac.compare_digest(previous[2],fingerprint)):
            raise ValueError("Эта операция уже использована. Проверь историю и открой новую форму.")
        return op,fingerprint,previous[1]
    return op,fingerprint,None


def mark_receipt(conn,uid,op,action,cid,fingerprint):
    conn.execute("INSERT INTO miniapp_ops(uid,op_id,action,car_id,created,payload_hash) VALUES(?,?,?,?,?,?)",(uid,op,action,cid,int(time.time()),fingerprint))
    conn.execute("DELETE FROM miniapp_ops WHERE created<?",(int(time.time())-86400*7,))


def save_selected(conn,uid,cid):
    conn.execute("""INSERT INTO user_settings(user_id,selected_car_id) VALUES(?,?) ON CONFLICT(user_id)
        DO UPDATE SET selected_car_id=excluded.selected_car_id""",(uid,cid))


def perform(conn,uid,data,car_limit=None):
    action=data.get("action")
    if action=="view":
        requested=data.get("car")
        if requested is not None and (type(requested) is not int or not 0<requested<2**53):
            raise ValueError("Автомобиль не найден.")
        conn.execute("BEGIN")
        result=snapshot(conn,uid,requested,car_limit)
        if requested is not None and result["selected"] is None:
            raise ValueError("Автомобиль не найден.")
        return result
    conn.execute("BEGIN IMMEDIATE")
    if action=="add_car":
        if car_limit is None:
            raise ValueError("Добавление пока доступно в чате.")
        op,fingerprint,previous=receipt(conn,uid,data,action,None,("name","make","model","engine","year","mileage"))
        if previous is not None:
            return snapshot(conn,uid,None,car_limit)
        maximum=car_limit(uid)
        if conn.execute("SELECT COUNT(*) FROM cars WHERE user_id=?",(uid,)).fetchone()[0]>=maximum:
            raise ValueError("Лимит автомобилей достигнут. Твои записи сохранены; тарифы — в чате.")
        fields=car_fields(data); km=int_field(data.get("mileage"))
        # Legacy production databases may still require the brand column.
        values={"user_id":uid,**fields,"mileage":str(km) if km is not None else "","created_at":datetime.now().isoformat(timespec="seconds")}
        if "brand" in {r[1] for r in conn.execute("PRAGMA table_info(cars)")}:
            values["brand"]=fields["make"]
        cid=conn.execute(f"INSERT INTO cars ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",tuple(values.values())).lastrowid
        save_selected(conn,uid,cid);mark_receipt(conn,uid,op,action,cid,fingerprint)
        return snapshot(conn,uid,cid,car_limit)
    cid=data.get("car")
    if type(cid) is not int or not 0<cid<2**53 or action not in ("select","mileage","service","plan","edit_car","fuel","complete_plan"):
        raise ValueError("Неверное действие.")
    car=conn.execute("SELECT id,mileage FROM cars WHERE user_id=? AND id=?",(uid,cid)).fetchone()
    if not car:
        raise ValueError("Автомобиль не найден.")
    if action=="select":
        save_selected(conn,uid,cid)
    elif action=="mileage":
        km=int_field(data.get("mileage"),True)
        old=mileage(car["mileage"])
        if old is not None and km<old:
            raise ValueError("Новый пробег меньше текущего. Для исправления открой редактирование в чате.")
        conn.execute("UPDATE cars SET mileage=? WHERE user_id=? AND id=?",(str(km),uid,cid))
        day=datetime.now(timezone.utc).date().isoformat()
        conn.execute("""INSERT INTO miniapp_mileage(uid,car_id,day,km) VALUES(?,?,?,?)
            ON CONFLICT(uid,car_id,day) DO UPDATE SET km=MAX(km,excluded.km)""",(uid,cid,day,km))
    else:
        fields={"service":("title","mileage","date","amount","currency","details"),"plan":("title","mileage","date"),
            "edit_car":("name","make","model","engine","year"),"fuel":("mileage","liters","amount","currency","full"),
            "complete_plan":("source","task_id")}[action]
        op,fingerprint,previous=receipt(conn,uid,data,action,cid,fields)
        if previous is not None:
            return snapshot(conn,uid,cid,car_limit)
        if action=="edit_car":
            values=car_fields(data)
            if "brand" in {r[1] for r in conn.execute("PRAGMA table_info(cars)")}:
                values["brand"]=values["make"]
            conn.execute(f"UPDATE cars SET {','.join(k+'=?' for k in values)} WHERE id=? AND user_id=?",(*values.values(),cid,uid))
        elif action=="fuel":
            km=int_field(data.get("mileage"),True)
            try:
                if any(not isinstance(data.get(key),str) for key in ("liters","amount","currency","full")):
                    raise ValueError()
                values=extras.parse_fuel(f"{km} {data['liters']} {data['amount']} {data['currency']} {data['full']}")
            except ValueError:
                raise ValueError("Проверь литры, сумму, валюту и тип заправки.") from None
            if extras.add_fuel(conn,uid,cid,values)!="ok":
                raise ValueError("Пробег меньше предыдущей заправки. Проверь число.")
        elif action=="complete_plan":
            task=data.get("task_id"); source=data.get("source")
            if type(task) is not int or not 0<task<2**53 or source not in ("l","n"):
                raise ValueError("Напоминание не найдено.")
            if source=="l":
                if task!=cid:raise ValueError("Напоминание не найдено.")
                cur=conn.execute("UPDATE maintenance SET notified=2 WHERE car_id=? AND COALESCE(notified,0)<2",(cid,))
            else:
                cur=conn.execute("UPDATE maintenance_tasks SET completed=1 WHERE id=? AND car_id=? AND completed=0",(task,cid))
            if not cur.rowcount:
                raise ValueError("Напоминание уже завершено или не найдено. Обнови данные.")
        elif action=="service":
            title=text_field(data.get("title",""),120,True)
            km=int_field(data.get("mileage"));date=date_field(data.get("date"))
            detail=text_field(data.get("details",""),500)
            amount=data.get("amount","");currency=data.get("currency","RUB")
            if currency not in ("RUB","EUR","USD"):
                raise ValueError("Выбери валюту.")
            minor=None
            if amount!="":
                if not isinstance(amount,str) or not re.fullmatch(r"[0-9]{1,9}(?:[.,][0-9]{1,2})?",amount):
                    raise ValueError("Укажи корректную сумму.")
                number=Decimal(amount.replace(",","."))
                if not 0<=number<=100_000_000:
                    raise ValueError("Проверь сумму.")
                minor=int(number*100)
            conn.execute("""INSERT INTO service_records(user_id,car_id,title,details,mileage,date,cost_minor,currency)
                VALUES(?,?,?,?,?,?,?,?)""",(uid,cid,title,detail,str(km) if km is not None else "",date,minor,currency if minor is not None else None))
            if km is not None and (mileage(car["mileage"]) is None or km>mileage(car["mileage"])):
                conn.execute("UPDATE cars SET mileage=? WHERE id=? AND user_id=?",(str(km),cid,uid))
        else:
            title=text_field(data.get("title",""),75,True);km=int_field(data.get("mileage"))
            due=date_field(data["date"],True) if data.get("date") else None
            if (km is None and due is None) or km==0:
                raise ValueError("Укажи дату или положительный пробег.")
            items=plans(conn,uid,cid)
            if any((row[0].casefold(),row[1],row[2])==(title.casefold(),due,km) for row in items):
                raise ValueError("Такое напоминание уже есть.")
            if len(items)>=20:
                raise ValueError("Максимум 20 активных напоминаний на автомобиль.")
            conn.execute("INSERT INTO maintenance_tasks(car_id,title,due,km,created_at) VALUES(?,?,?,?,?)",
                         (cid,title,due,km,datetime.now().isoformat(timespec="seconds")))
        mark_receipt(conn,uid,op,action,cid,fingerprint)
    return snapshot(conn,uid,cid,car_limit)


def make_app(token,db_factory,car_limit=None,diagnostics=None):
    gate=asyncio.Semaphore(2)
    upload_gate=asyncio.Semaphore(1)
    global_count=[0,0]
    user_counts={}
    workers=set()
    def throttled(seconds):
        return web.json_response({"error":"Слишком много запросов. Повтори немного позже."},status=429,
                                 headers={"Retry-After":str(max(1,seconds))})
    @web.middleware
    async def safeguards(request,handler):
        try:
            response=await handler(request)
        except web.HTTPException as exc:
            response=exc
        except Exception as exc:
            # Do not log request content, signed initData or user data.
            log.warning("Garage request failed: %s",type(exc).__name__)
            response=web.json_response({"error":"Гараж временно недоступен. Повтори позже."},status=503)
        response.headers.update({
            "Cache-Control":"no-store", "X-Content-Type-Options":"nosniff", "Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'self' https://telegram.org; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org",
            "Permissions-Policy":"camera=(), microphone=(), geolocation=()",
        })
        return response

    app=web.Application(client_max_size=16*1024,middlewares=[safeguards])
    async def asset(request):
        name={"/app":"index.html","/app/":"index.html","/app/style.css":"style.css","/app/app.js":"app.js","/app/catalog.json":"catalog.json","/app/tools.js":"tools.js"}.get(request.path)
        if not name:
            raise web.HTTPNotFound()
        return web.FileResponse(STATIC/name)

    def budget(uid):
        tick=int(time.monotonic()//60)
        if global_count[0]!=tick:
            global_count[:]=[tick,0];user_counts.clear()
        return 60-int(time.monotonic())%60 if user_counts.get(uid,0)>=30 or global_count[1]>=240 else 0

    def count(uid):
        user_counts[uid]=user_counts.get(uid,0)+1;global_count[1]+=1

    async def api(request):
        if request.content_type!="application/json":
            return web.json_response({"error":"Неверный формат."},status=415)
        try:
            data=await asyncio.wait_for(request.json(),timeout=5)
            if not isinstance(data,dict):
                raise ValueError()
            uid=validate_init_data(data.get("initData"),token)
        except (ValueError,TypeError,UnicodeError,asyncio.TimeoutError):
            return web.json_response({"error":"Открой приложение заново через Telegram."},status=401)
        # Static resources and unauthenticated traffic cannot spend the shared
        # authenticated work budget. No trust in arbitrary forwarded IP headers.
        wait=budget(uid)
        if wait:return throttled(wait)
        if gate.locked():return throttled(2)
        await gate.acquire();count(uid)
        def work():
            with db_factory() as conn:
                action=data.get("action")
                if isinstance(action,str) and action in garage_tools.TOOL_ACTIONS:
                    return garage_tools.perform_tool(conn,uid,data,diagnostics)
                result=perform(conn,uid,data,car_limit)
                result["diagnosticEnabled"]=diagnostics is not None
                return result
        # A disconnected client must not release a slot while its SQLite thread
        # is still running. Keep the worker alive until commit/rollback completes.
        task=asyncio.create_task(asyncio.to_thread(work))
        workers.add(task)
        def finished(done):
            workers.discard(done)
            gate.release()
            if not done.cancelled():
                done.exception()
        task.add_done_callback(finished)
        try:
            result=await asyncio.shield(task)
        except ValueError as exc:
            return web.json_response({"error":str(exc) or "Проверь данные."},status=400)
        return web.json_response(result)

    async def upload(request):
        try:uid=validate_init_data(request.headers.get("X-Telegram-Init-Data"),token)
        except (ValueError,TypeError,UnicodeError):
            return web.json_response({"error":"Открой приложение заново через Telegram."},status=401)
        if request.content_type!="multipart/form-data":
            return web.json_response({"error":"Неверный формат."},status=415)
        if request.content_length is not None and request.content_length>garage_tools.MAX_MEDIA+65536:
            return web.json_response({"error":"Файл больше 20 МБ."},status=413)
        wait=budget(uid)
        if wait:return throttled(wait)
        if upload_gate.locked() or gate.locked():return throttled(3)
        await upload_gate.acquire();await gate.acquire();count(uid)

        async def work():
            with tempfile.TemporaryDirectory(prefix="ad-web-") as temp:
                async def receive():
                    reader=await request.multipart();meta=await reader.next()
                    if not meta or meta.name!="meta" or meta.filename:raise ValueError("Неверный формат.")
                    raw=bytearray()
                    while True:
                        chunk=await meta.read_chunk(8192)
                        if not chunk:break
                        raw.extend(chunk)
                        if len(raw)>8192:raise ValueError("Слишком длинное описание.")
                    data=json.loads(raw)
                    if not isinstance(data,dict):raise ValueError("Неверный формат.")
                    cid=data.get("car");kind=data.get("kind")
                    if kind not in ("text","sound","photo","car_photo","remove_car_photo"):raise ValueError("Неверный тип файла.")
                    if kind in ("text","sound","photo") and diagnostics is None:raise ValueError("Диагностика пока доступна в чате.")
                    # Reject a mismatching owner before accepting any file bytes.
                    def check_owner():
                        with db_factory() as conn:garage_tools.owned(conn,uid,cid)
                    await asyncio.to_thread(check_owner)
                    path=None;digest=""
                    part=await reader.next()
                    if kind in ("sound","photo","car_photo"):
                        if not part or part.name!="file":raise ValueError("Выбери файл.")
                        path=Path(temp)/"upload.bin";hasher=hashlib.sha256();size=0
                        maximum=garage_tools.MAX_CAR_PHOTO if kind=="car_photo" else garage_tools.MAX_MEDIA
                        with path.open("xb") as out:
                            path.chmod(0o600)
                            while True:
                                chunk=await part.read_chunk(65536)
                                if not chunk:break
                                size+=len(chunk)
                                if size>maximum:raise ValueError("Файл слишком большой.")
                                out.write(chunk);hasher.update(chunk)
                        if not size:raise ValueError("Файл пуст.")
                        digest=hasher.hexdigest()
                        part=await reader.next()
                    if part is not None:raise ValueError("Лишнее содержимое запроса.")
                    return data,path,digest
                try:data,path,digest=await asyncio.wait_for(receive(),timeout=40)
                except asyncio.TimeoutError:raise ValueError("Загрузка заняла слишком много времени. Повтори позже.") from None
                except (json.JSONDecodeError,UnicodeError,AssertionError):raise ValueError("Неверный формат загрузки.") from None
                kind=data["kind"];cid=data["car"]
                if kind in ("car_photo","remove_car_photo"):
                    if kind=="car_photo":
                        try:
                            if diagnostics is not None:
                                if diagnostics.media_slots.locked():raise ValueError("Обработка файлов занята. Повтори позже.")
                                async with diagnostics.media_slots:jpeg=await asyncio.to_thread(garage_tools.photo_preview,path)
                            else:jpeg=await asyncio.to_thread(garage_tools.photo_preview,path)
                        except ValueError:raise
                        except Exception:raise ValueError("Не удалось прочитать фото. Выбери JPEG, PNG или WebP до 5 МБ.") from None
                    else:jpeg=None
                    def save():
                        with db_factory() as conn:return garage_tools.save_photo(conn,uid,cid,jpeg)
                    return await asyncio.to_thread(save)
                return await diagnostics.run(uid,cid,kind,data.get("symptoms",""),data.get("operation"),data.get("external"),path,digest)

        task=asyncio.create_task(work());workers.add(task)
        def finished(done):
            workers.discard(done);gate.release();upload_gate.release()
            if not done.cancelled():done.exception()
        task.add_done_callback(finished)
        try:result=await asyncio.shield(task)
        except ValueError as exc:return web.json_response({"error":str(exc) or "Проверь данные."},status=400)
        return web.json_response(result)

    for path in ("/app","/app/","/app/style.css","/app/app.js","/app/catalog.json","/app/tools.js"):
        app.router.add_get(path,asset)
    app.router.add_post("/app/api",api)
    app.router.add_post("/app/upload",upload)
    return app


async def start(token,db_factory,car_limit=None,diagnostics=None):
    if not app_url():
        return None
    value=os.getenv("PORT","")
    if not re.fullmatch(r"[0-9]{1,5}",value) or not 1024<=int(value)<=65535:
        return None
    runner=web.AppRunner(make_app(token,db_factory,car_limit,diagnostics),access_log=None,shutdown_timeout=5)
    await runner.setup()
    try:
        await web.TCPSite(runner,"0.0.0.0",int(value)).start()
    except BaseException:
        await runner.cleanup()
        raise
    return runner
