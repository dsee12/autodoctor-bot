"""Private Mini App tools. Media are temporary; only stripped car photos persist.
The diagnostic engine shares the chat's analysis, quota and history tables.
"""
import asyncio
import base64
import hashlib
import html
import io
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import acoustics
import advanced
import diagnostic_flow as driver
import driver_assistant as assistant
import extras
import media_tools

MAX_MEDIA=20*1024*1024
MAX_CAR_PHOTO=5*1024*1024
TOOL_ACTIONS={'guide','limits','book','lights','car_photo','report','history_page'}


def init(conn):
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS garage_photos (
      car_id INTEGER PRIMARY KEY REFERENCES cars(id) ON DELETE CASCADE,
      uid INTEGER NOT NULL, jpeg BLOB NOT NULL CHECK(length(jpeg)<=250000));
    CREATE TABLE IF NOT EXISTS garage_diagnosis_ops (
      uid INTEGER NOT NULL, operation TEXT NOT NULL, fingerprint TEXT NOT NULL,
      diagnosis_id INTEGER NOT NULL REFERENCES diagnostics(id) ON DELETE CASCADE,
      kind TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(uid,operation));
    CREATE INDEX IF NOT EXISTS garage_diagnosis_ops_created ON garage_diagnosis_ops(created);
    ''')


def owned(conn,uid,cid):
    if type(cid) is not int or not 0<cid<2**53:raise ValueError('Выбери автомобиль.')
    car=conn.execute('SELECT * FROM cars WHERE id=? AND user_id=?',(cid,uid)).fetchone()
    if not car:raise ValueError('Автомобиль не найден.')
    return car


def clean_text(value,max_len=1000):
    if not isinstance(value,str) or len(value)>max_len or any(ord(x)<32 and x not in '\n\r\t' for x in value):
        raise ValueError('Проверь описание и его длину.')
    return value.strip()


def plain(value):
    return html.unescape(re.sub(r'</?(?:b|i|code)>','',str(value or '')))


def car_photo(conn,uid,cid):
    owned(conn,uid,cid)
    row=conn.execute('SELECT jpeg FROM garage_photos WHERE uid=? AND car_id=?',(uid,cid)).fetchone()
    return {'photo':'data:image/jpeg;base64,'+base64.b64encode(row[0]).decode() if row else None}


def photo_preview(path):
    # Use the same decoded-size checks as diagnostic photos, then further shrink.
    from PIL import Image
    raw=base64.b64decode(media_tools.preview(path).split(',',1)[1])
    with Image.open(io.BytesIO(raw)) as im:
        im.thumbnail((768,768))
        for dimensions in (768,640,512):
            im.thumbnail((dimensions,dimensions))
            for quality in (78,68,56):
                out=io.BytesIO();im.save(out,'JPEG',quality=quality,optimize=True)
                if out.tell()<=250000:return out.getvalue()
        raise ValueError('Фото слишком большое. Выбери снимок меньшего размера.')


def save_photo(conn,uid,cid,jpeg):
    conn.execute('BEGIN IMMEDIATE');owned(conn,uid,cid)
    if jpeg is None:conn.execute('DELETE FROM garage_photos WHERE uid=? AND car_id=?',(uid,cid))
    else:conn.execute('''INSERT INTO garage_photos(car_id,uid,jpeg) VALUES(?,?,?)
        ON CONFLICT(car_id) DO UPDATE SET jpeg=excluded.jpeg,uid=excluded.uid''',(cid,uid,jpeg))
    return car_photo(conn,uid,cid)


def service_book(conn,uid,cid,offset):
    car=owned(conn,uid,cid)
    if type(offset) is not int or not 0<=offset<=10000:raise ValueError('Некорректная страница.')
    rows=conn.execute('''SELECT date,title,details,mileage,cost_minor,currency FROM service_records
        WHERE user_id=? AND car_id=? ORDER BY date DESC,id DESC LIMIT 16 OFFSET ?''',(uid,cid,offset)).fetchall()
    records=[dict(date=str(r[0] or '')[:10],title=str(r[1] or '')[:120],detail=str(r[2] or '')[:500],mileage=str(r[3] or '')[:24],amount=r[4],currency=r[5]) for r in rows[:15]]
    return {'records':records,'next':offset+15 if len(rows)>15 and offset<10000 else None,'car':car['id']}


def history_page(conn,uid,cid,category="all",query="",cursor=None):
    """Private, server-side journal search with stable keyset pagination.

    Search is literal Unicode text, not an SQL wildcard. Every record source
    is scoped by UID and car, including when a client supplies a forged cursor.
    """
    owned(conn,uid,cid)
    kinds=("service","diag","fuel")
    if category not in ("all",*kinds):raise ValueError("Выбери тип записей.")
    query=clean_text(query,120)
    if re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}",query):
        day,month,year=query.split(".");query=f"{year}-{month}-{day}"
    def folded(value):return plain(value).casefold().replace("ё","е")
    query=folded(query)
    if cursor is None:
        before=(None,"",0)
    elif (isinstance(cursor,list) and len(cursor)==3 and isinstance(cursor[0],str)
          and len(cursor[0])<=64 and cursor[1] in kinds and type(cursor[2]) is int and 0<cursor[2]<2**53):
        before=tuple(cursor)
    else:raise ValueError("Страница устарела. Начни поиск заново.")
    conn.create_function("ad_fold",1,folded,deterministic=True)
    records=conn.execute("""WITH entries(kind,stamp,id,title,detail,amount,currency,km) AS (
        SELECT 'service',coalesce(substr(date,1,64),''),id,title,details,cost_minor,currency,mileage
          FROM service_records WHERE user_id=? AND car_id=?
        UNION ALL SELECT 'diag',coalesce(substr(created_at,1,64),''),id,symptoms,analysis,NULL,NULL,NULL
          FROM diagnostics WHERE user_id=? AND car_id=?
        UNION ALL SELECT 'fuel',coalesce(substr(created,1,64),''),id,'Заправка',
          (CASE WHEN full=1 THEN 'Полный бак' ELSE 'Частичная заправка' END)||' · '||(ml/1000.0)||' л',
          cost_minor,currency,km FROM fuel_records WHERE uid=? AND car_id=?
        )
        SELECT * FROM entries WHERE (?='all' OR kind=?)
          AND (?='' OR instr(ad_fold(coalesce(title,'')||' '||coalesce(detail,'')||' '||stamp),?)>0)
          AND (? IS NULL OR (stamp,kind,id)<(?,?,?))
        ORDER BY stamp DESC,kind DESC,id DESC LIMIT 16""",
        (uid,cid,uid,cid,uid,cid,category,category,query,query,before[0],*before)).fetchall()
    result=[]
    for row in records[:15]:
        detail=plain(row["detail"])
        raw=str(row["km"] if row["km"] is not None else "").strip()
        km=int(re.sub(r"[ \u00a0\u202f]","",raw)) if re.fullmatch(r"(?:[0-9]{1,7}|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,2})",raw) else None
        if km is not None and not 0<=km<=3000000:km=None
        currency=row["currency"] if row["currency"] in ("RUB","EUR","USD") else None
        amount=row["amount"] if currency and type(row["amount"]) is int and row["amount"]>=0 else None
        result.append(dict(kind=row["kind"],date=row["stamp"][:10],title=str(row["title"] or "")[:200],
                           detail=detail[:6000],truncated=len(detail)>6000,mileage=km,currency=currency,amount=amount))
    last=records[14] if len(records)>15 else None
    return {"records":result,"next":[last["stamp"],last["kind"],last["id"]] if last is not None else None}


def _report_pdf(conn,uid,cid):
    """Produce a real Unicode PDF (no external service, fixed maximum content)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    from reportlab.lib.colors import HexColor
    car=owned(conn,uid,cid)
    font='ADDejaVu'
    # ReportLab's registry is process-global. Registration is serialized by the
    # GIL, but repeat registration under a short lock is harmless and avoided.
    import threading
    with _font_lock:
        if font not in pdfmetrics.getRegisteredFontNames():
            raw=base64.b64decode((Path(__file__).parent/'fonts'/'DejaVuSans-subset.ttf.b64').read_bytes())
            pdfmetrics.registerFont(TTFont(font,io.BytesIO(raw)))
    buf=io.BytesIO();c=canvas.Canvas(buf,pagesize=(595.28,841.89),pageCompression=1)
    c.setTitle('AutoDoctor report');c.setAuthor('AutoDoctor');x=42;y=0;page=0
    def new_page():
        nonlocal y,page
        if page:c.showPage()
        page+=1;c.setFillColor(HexColor('#202b23'));c.rect(0,777,595.28,65,fill=1,stroke=0)
        c.setFillColor(HexColor('#ffffff'));c.setFont(font,20);c.drawString(x,804,'АВТОДОКТОР')
        c.setFont(font,10);c.drawRightString(553,803,f'Отчёт для мастера  /  {page}')
        c.setFont(font,9);c.setFillColor(HexColor('#525852'));c.drawString(x,29,'Предварительная информация · требуется осмотр автомобиля');y=750
    def block(value,size=10,bold=False):
        nonlocal y
        # Escape all control and unsupported emoji; Cyrillic, Latin, punctuation and currency remain.
        text=re.sub(r'[^\u0020-\u024f\u0400-\u052f\u2000-\u206f\u20a0-\u20cf\u2190-\u21ff\u25a0-\u25ff\n]', ' ', plain(value))
        for paragraph in text.split('\n'):
            line='';width=0.0
            for char in paragraph:
                advance=pdfmetrics.stringWidth(char,font,size)
                if width+advance>507:
                    if y<50:new_page()
                    c.setFont(font,size);c.setFillColor(HexColor('#27372b' if bold else '#202124'));c.drawString(x,y,line);y-=size+5;line='';width=0.0
                line+=char;width+=advance
            if y<50:new_page()
            c.setFont(font,size);c.setFillColor(HexColor('#27372b' if bold else '#202124'));c.drawString(x,y,line);y-=size+5
        y-=5
    new_page();block('Автомобиль',15,True)
    block(' '.join(str(car[k] or '')[:120] for k in ('make','model','year','engine','name')).strip(),12)
    block('Пробег: '+str(car['mileage'] or 'не указан')[:24]+' км · '+datetime.now(timezone.utc).date().isoformat())
    block('Данные введены владельцем. Версии неисправностей предварительные. Согласуйте работы и стоимость до замены деталей.')
    block('Диагностика (до 12 последних обращений)',13,True)
    rows=conn.execute('''SELECT created_at,symptoms,analysis FROM diagnostics WHERE user_id=? AND car_id=? ORDER BY id DESC LIMIT 12''',(uid,cid)).fetchall()
    if not rows:block('Нет записей.')
    for r in rows:
        block(str(r[0] or '')[:16]+' · '+str(r[1] or '')[:450],11,True);block(str(r[2] or '')[:1500] or 'Результат не указан.')
    block('Сервисная книжка (до 20 последних записей)',13,True)
    rows=conn.execute('''SELECT date,title,details,mileage,cost_minor,currency FROM service_records WHERE user_id=? AND car_id=? ORDER BY date DESC,id DESC LIMIT 20''',(uid,cid)).fetchall()
    if not rows:block('Нет записей.')
    for r in rows:
        block(str(r[0] or '')[:10]+' · '+str(r[1] or '')[:120],11,True)
        block('Пробег: '+str(r[3] or 'не указан')[:24]+(' · '+str(r[4]/100)+' '+r[5] if r[4] is not None and r[5] in ('RUB','EUR','USD') else '')+'\n'+str(r[2] or '')[:500])
    c.save();return buf.getvalue()


import threading
_font_lock=threading.Lock()
_pdf_lock=threading.Lock()


def report_pdf(conn,uid,cid):
    if not _pdf_lock.acquire(blocking=False):raise ValueError("Формируется другой PDF. Повтори немного позже.")
    try:return _report_pdf(conn,uid,cid)
    finally:_pdf_lock.release()


class DiagnosticEngine:
    def __init__(self,db,allowance,bonus_balance,critical,build,media_slots):
        self.db=db;self.allowance=allowance;self.bonus_balance=bonus_balance
        self.critical=critical;self.build=build;self.media_slots=media_slots

    def limits(self,uid):
        today=datetime.now(timezone.utc).date().isoformat()
        with self.db() as conn:
            rows=dict(conn.execute('SELECT kind,n FROM daily_usage WHERE uid=? AND day=?',(uid,today)))
        return {'limits':{k:max(0,self.allowance(uid,k)-rows.get(k,0)) for k in ('text','sound','photo')},'bonus':self.bonus_balance(uid)}

    def validate_vehicle(self,car,symptoms):
        if driver.ambiguous_vehicle(symptoms):raise ValueError('В описании несколько машин. Выбери одну точную модель.')
        parsed=driver.parse_vehicle(symptoms,vehicle_entry=True)
        if parsed:
            make,model,year,_=driver.vehicle_details(*parsed)
            if not driver.matches_vehicle(car,make,model,year):
                raise ValueError('В описании другая модель. Выбери правильный автомобиль в гараже.')

    def guide(self,conn,uid,cid,data):
        car=owned(conn,uid,cid);text=clean_text(data.get('symptoms',''));warnings=self.critical(text)
        if warnings:return {'critical':True,'first':plain(driver.first_action(text,warnings)), 'question':None}
        self.validate_vehicle(car,text)
        asked=data.get('asked',[])
        if not isinstance(asked,list) or len(asked)>3 or any(not isinstance(k,str) or len(k)>50 for k in asked):raise ValueError('Проверь ответы.')
        q=assistant.next_question(text,asked) if len(asked)<3 else None
        return {'critical':False,'first':plain(driver.first_action(text,[])), 'question':{'key':q.key,'text':q.text,'options':q.options} if q else None}

    def _prior(self,conn,uid,operation,fingerprint):
        row=conn.execute('''SELECT o.fingerprint,d.id,d.analysis,d.car_id,o.kind FROM garage_diagnosis_ops o
            JOIN diagnostics d ON d.id=o.diagnosis_id AND d.user_id=o.uid
            WHERE o.uid=? AND o.operation=?''',(uid,operation)).fetchone()
        if not row:return None
        if row[0]!=fingerprint:raise ValueError('Эта операция уже использована. Создай новую проверку.')
        return {'diagnosis':row[1],'analysis':plain(row[2]),'car':row[3],'kind':row[4],'saved':True}

    async def run(self,uid,cid,kind,symptoms,operation,external,path=None,digest=''):
        if kind not in ('text','sound','photo') or not isinstance(operation,str) or not re.fullmatch(r'[0-9a-f]{32}',operation):raise ValueError('Неверный запрос.')
        if type(external) is not bool:raise ValueError('Укажи согласие на обработку.')
        symptoms=clean_text(symptoms)
        if kind=='text' and (path is not None or driver.needs_symptom_detail(symptoms)):raise ValueError('Опиши конкретный симптом. Лимит не списан.')
        if kind!='text' and path is None:raise ValueError('Выбери файл.')
        fingerprint=hashlib.sha256(json.dumps([cid,kind,symptoms,external,digest],ensure_ascii=True,separators=(',',':')).encode()).hexdigest()
        with self.db() as conn:
            car=owned(conn,uid,cid)
            prior=self._prior(conn,uid,operation,fingerprint)
        if prior:return {**prior,**self.limits(uid)}
        warnings=self.critical(symptoms)
        if warnings:
            return {'critical':True,'analysis':plain(driver.first_action(symptoms,warnings)),'saved':False,**self.limits(uid)}
        if kind=='photo' and not external:raise ValueError('Для распознавания фото требуется отдельное согласие на передачу уменьшенного снимка сервису анализа.')
        self.validate_vehicle(car,symptoms)
        if self.limits(uid)['limits'][kind]<=0 and not (kind=='text' and self.bonus_balance(uid)>0):raise ValueError('Дневной лимит этого вида проверок исчерпан.')
        image=None;measurement='';features=None;note=''
        if path is not None:
            if self.media_slots.locked():raise ValueError('Обработка файлов занята. Повтори позже. Лимит не списан.')
            try:
                async with self.media_slots:
                    if kind=='photo':image=await asyncio.to_thread(media_tools.preview,path)
                    else:measurement=await asyncio.to_thread(media_tools.sound,path)
            except Exception:
                raise ValueError('Не удалось прочитать файл. Поддерживаются обычные аудио, видео, JPEG, PNG и WebP. Лимит не списан.') from None
            if kind=='sound':
                if not measurement.startswith('Измерено'):raise ValueError(str(measurement)+' Лимит не списан.')
                features=acoustics.safe_features(getattr(measurement,'features',None));note='🎙 '+str(measurement)
        analysis=await self.build(uid,car,symptoms,warnings,image,measurement,features,note,external=external)
        # Commit with the SAME chat usage counter, bonuses and referral rules.
        # Do not keep raw web media. The sound measurements/history are sufficient.
        with self.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            current=conn.execute('SELECT * FROM cars WHERE user_id=? AND id=?',(uid,cid)).fetchone()
            prior=self._prior(conn,uid,operation,fingerprint)
            if not prior:driver.assert_same_vehicle(car,current)
            if prior:result=prior
            else:
                day=datetime.now(timezone.utc).date().isoformat();limit=self.allowance(uid,kind)
                row=conn.execute('SELECT n FROM daily_usage WHERE uid=? AND kind=? AND day=?',(uid,kind,day)).fetchone()
                if (row[0] if row else 0)>=limit and not (kind=='text' and (advanced.spend_promo(conn,uid) or extras.spend_bonus(conn,uid))):raise ValueError('Дневной лимит исчерпан. Запись не создана.')
                conn.execute('INSERT INTO daily_usage VALUES(?,?,?,1) ON CONFLICT(uid,kind,day) DO UPDATE SET n=n+1',(uid,kind,day))
                did=conn.execute('''INSERT INTO diagnostics(user_id,car_id,symptoms,media_path,media_type,status,created_at,analysis)
                    VALUES(?,?,?,'',?,'Сохранено',?,?)''',(uid,cid,symptoms,kind if kind!='text' else '',datetime.now().isoformat(timespec='seconds'),analysis)).lastrowid
                if features:acoustics.save(conn,did,features)
                extras.grant_referral(conn,uid)
                conn.execute('INSERT INTO garage_diagnosis_ops VALUES(?,?,?,?,?,?)',(uid,operation,fingerprint,did,kind,int(time.time())))
                conn.execute('DELETE FROM garage_diagnosis_ops WHERE created<?',(int(time.time())-7*86400,))
                result={'diagnosis':did,'analysis':plain(analysis),'car':cid,'kind':kind,'saved':True}
        return {**result,**self.limits(uid)}


def perform_tool(conn,uid,data,engine=None):
    action=data.get('action');cid=data.get('car')
    if action=='lights':return {'lights':[{'key':k,'title':v[0],'advice':v[1]} for k,v in assistant.PANEL_SYMBOLS.items()]}
    if action=='limits':return engine.limits(uid) if engine else {'limits':None,'bonus':0}
    if action=='guide':
        if not engine:raise ValueError('Диагностика пока доступна в чате.')
        return engine.guide(conn,uid,cid,data)
    if action=='book':return service_book(conn,uid,cid,data.get('offset',0))
    if action=='history_page':return history_page(conn,uid,cid,data.get('category','all'),data.get('query',''),data.get('cursor'))
    if action=='car_photo':return car_photo(conn,uid,cid)
    if action=='report':return {'pdf':base64.b64encode(report_pdf(conn,uid,cid)).decode()}
    raise ValueError('Неизвестный инструмент.')
