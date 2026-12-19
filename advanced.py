"""Local tools for AutoDoctor 3.0. No user data leaves this module except an
explicit VIN request to the fixed, public NHTSA vPIC endpoint."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import asyncio
import hashlib
import re
import secrets
import time
import aiohttp

VIN_URL = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/"
VIN_GATE = asyncio.Semaphore(2)
VIN_PATTERN = r"[A-HJ-NPR-Z0-9]{17}"
PROMO_PATTERN = r"AD-[A-Z0-9]{16}"
HEALTH_KINDS = {"handler", "analysis", "backup", "vin", "background"}


def day():
    return datetime.now(timezone.utc).date().isoformat()


def init(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS diagnosis_ratings(
        diagnosis_id INTEGER PRIMARY KEY REFERENCES diagnostics(id) ON DELETE CASCADE,
        uid INTEGER NOT NULL, score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 5));
    CREATE TABLE IF NOT EXISTS promo_codes(
        id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
        credits INTEGER NOT NULL CHECK(credits BETWEEN 1 AND 20),
        capacity INTEGER NOT NULL CHECK(capacity BETWEEN 1 AND 1000),
        expires INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS promo_claims(
        promo_id INTEGER NOT NULL REFERENCES promo_codes(id),
        uid INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY(promo_id,uid));
    CREATE INDEX IF NOT EXISTS promo_claim_owner ON promo_claims(uid,day);
    CREATE TABLE IF NOT EXISTS promo_balances(
        uid INTEGER PRIMARY KEY, balance INTEGER NOT NULL CHECK(balance>=0));
    CREATE TABLE IF NOT EXISTS tool_daily(
        uid INTEGER NOT NULL, kind TEXT NOT NULL, day TEXT NOT NULL,
        n INTEGER NOT NULL, PRIMARY KEY(uid,kind,day));
    CREATE TABLE IF NOT EXISTS operation_health(
        day TEXT NOT NULL, kind TEXT NOT NULL, failures INTEGER NOT NULL,
        PRIMARY KEY(day,kind));
    CREATE TABLE IF NOT EXISTS health_notices(
        kind TEXT PRIMARY KEY, last_sent INTEGER NOT NULL, observed INTEGER NOT NULL,
        day TEXT NOT NULL);
    """)


def rate_tool(conn, uid, kind, maximum, date=None):
    """Atomic rate counter under the caller's BEGIN IMMEDIATE transaction."""
    date = date or day()
    current = conn.execute("SELECT n FROM tool_daily WHERE uid=? AND kind=? AND day=?",
                           (uid, kind, date)).fetchone()
    if current and current[0] >= maximum:
        return False
    conn.execute("""INSERT INTO tool_daily(uid,kind,day,n) VALUES(?,?,?,1)
      ON CONFLICT(uid,kind,day) DO UPDATE SET n=n+1""", (uid, kind, date))
    # Bound storage; current UTC day and recent history only.
    old = (datetime.fromisoformat(date) - timedelta(days=14)).date().isoformat()
    conn.execute("DELETE FROM tool_daily WHERE day<?", (old,))
    return True


def normalize_vin(raw):
    value = (raw or "").strip().upper()
    if not re.fullmatch(VIN_PATTERN, value, re.ASCII):
        raise ValueError("vin")
    return value


async def decode_vin(vin):
    """No VIN in logs, cache, database, or results. Fixed HTTPS host, no redirects.
    vPIC covers manufacturer submissions for the US market; partial results possible."""
    vin = normalize_vin(vin)
    if VIN_GATE.locked():
        return None
    try:
        async with VIN_GATE:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                async with session.get(VIN_URL + vin, params={"format": "json"}, allow_redirects=False) as response:
                    if response.status != 200:
                        return None
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(8192):
                        raw.extend(chunk)
                        if len(raw) > 262144:
                            return None
                    import json
                    data = json.loads(raw)
        results = data.get("Results")
        if not isinstance(results, list) or not results or not isinstance(results[0], dict):
            return None
        row = results[0]
        if vin in str(row.get("Make","")).upper() or vin in str(row.get("Model","")).upper():
            return None
        # Select only specification fields; never echo VIN or opaque error messages.
        labels = (("Make","Марка / Make"), ("Model","Модель / Model"),
                  ("ModelYear","Год / Year"), ("BodyClass","Кузов / Body"),
                  ("FuelTypePrimary","Топливо / Fuel"), ("DisplacementL","Объём, л / Displacement, L"),
                  ("EngineCylinders","Цилиндры / Cylinders"), ("PlantCountry","Страна сборки / Plant country"))
        fields = []
        for field,label in labels:
            value = row.get(field)
            if isinstance(value, str) and value.strip() and vin not in value.upper() and value.strip() not in ("0","Not Applicable","Not Applicable (N/A)"):
                fields.append((label, value.strip()[:100]))
        # Any decoder error means partial or unverified data, not a confirmed VIN.
        complete = str(row.get("ErrorCode","")).strip() == "0"
        return fields, complete
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, AttributeError):
        return None


def digest(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def create_promo(conn, credits, uses, days, now=None):
    if not (1 <= credits <= 20 and 1 <= uses <= 1000 and 1 <= days <= 90):
        raise ValueError("promo")
    now = int(time.time()) if now is None else int(now)
    code = "AD-" + secrets.token_hex(8).upper()
    pid = conn.execute("INSERT INTO promo_codes(digest,credits,capacity,expires) VALUES(?,?,?,?)",
                       (digest(code),credits,uses,now+days*86400)).lastrowid
    return pid,code


def redeem_promo(conn, uid, raw, now=None):
    code = (raw or "").strip().upper()
    if not re.fullmatch(PROMO_PATTERN, code, re.ASCII):
        return "invalid",0
    now = int(time.time()) if now is None else int(now)
    row = conn.execute("SELECT * FROM promo_codes WHERE digest=?", (digest(code),)).fetchone()
    if not row or not row["enabled"] or row["expires"] <= now:
        return "invalid",0
    if conn.execute("SELECT 1 FROM promo_claims WHERE promo_id=? AND uid=?", (row["id"],uid)).fetchone():
        return "claimed",0
    if conn.execute("SELECT COUNT(*) FROM promo_claims WHERE promo_id=?", (row["id"],)).fetchone()[0] >= row["capacity"]:
        return "invalid",0
    conn.execute("INSERT INTO promo_claims VALUES(?,?,?)",(row["id"],uid,day()))
    conn.execute("""INSERT INTO promo_balances(uid,balance) VALUES(?,?)
         ON CONFLICT(uid) DO UPDATE SET balance=balance+excluded.balance""",(uid,row["credits"]))
    return "ok",row["credits"]


def promo_balance(conn, uid):
    row=conn.execute("SELECT balance FROM promo_balances WHERE uid=?",(uid,)).fetchone()
    return row[0] if row else 0


def spend_promo(conn, uid):
    return conn.execute("UPDATE promo_balances SET balance=balance-1 WHERE uid=? AND balance>0",(uid,)).rowcount==1


def set_rating(conn, uid, diag_id, score):
    if not 1<=score<=5 or not conn.execute("SELECT 1 FROM diagnostics WHERE id=? AND user_id=?",(diag_id,uid)).fetchone():
        return False
    conn.execute("""INSERT INTO diagnosis_ratings VALUES(?,?,?)
      ON CONFLICT(diagnosis_id) DO UPDATE SET score=excluded.score WHERE uid=excluded.uid""",(diag_id,uid,score))
    return True


def cost_history(conn, uid, car_id):
    """Last six UTC calendar months. Currencies never combined or converted."""
    now = datetime.now(timezone.utc)
    months = []
    for delta in reversed(range(6)):
        y,m=divmod(now.year*12+now.month-1-delta,12)
        months.append(f"{y:04d}-{m+1:02d}")
    last_year,last_month=divmod(now.year*12+now.month,12)
    first=months[0]+"-01"
    end=f"{last_year:04d}-{last_month+1:02d}-01"
    records = conn.execute("""
        SELECT month,currency,part,SUM(amount) FROM (
          SELECT substr(date,1,7) month,currency,'service' part,cost_minor amount
          FROM service_records WHERE user_id=? AND car_id=? AND date>=? AND date<? AND cost_minor IS NOT NULL
          UNION ALL
          SELECT substr(created,1,7),currency,'fuel',cost_minor FROM fuel_records WHERE uid=? AND car_id=? AND created>=? AND created<?
        ) WHERE month>=? AND month<=? AND currency IN ('RUB','EUR','USD')
        GROUP BY month,currency,part
        """,(uid,car_id,first,end,uid,car_id,first,end,months[0],months[-1])).fetchall()
    costs={}
    for month,currency,part,total in records:
        costs.setdefault(currency,{})[(month,part)]=max(0,total)
    return months,costs


def fuel_cycles(conn,uid,cid):
    # Walk backwards: the six most recent complete cycles do not require
    # reading or materializing the entire fuel history.
    rows = conn.execute("SELECT km,ml,full FROM fuel_records WHERE uid=? AND car_id=? ORDER BY id DESC",(uid,cid))
    cycles=[]; end=None; ml=0
    for km,amount,full in rows:
        if full:
            if end is not None and end>km:
                cycles.append((end,float(Decimal(ml)/Decimal(10*(end-km)))))
                if len(cycles)==6: break
            end=km; ml=amount
        elif end is not None:
            ml+=amount
    return list(reversed(cycles))


def mileage_history(conn,uid,cid):
    rows=conn.execute("""SELECT stamp,mileage FROM (
        SELECT substr(date,1,10) stamp,mileage FROM service_records WHERE user_id=? AND car_id=?
        UNION ALL SELECT substr(created,1,10),CAST(km AS TEXT) FROM fuel_records WHERE uid=? AND car_id=?
      ) ORDER BY stamp DESC LIMIT 100""",(uid,cid,uid,cid))
    by_day={}
    for stamp,mileage in rows:
        try:
            datetime.strptime(stamp,"%Y-%m-%d")
            km=int(str(mileage).replace(" ","").replace("\u00a0", ""))
            if not 0<=km<=3000000:
                continue
        except (ValueError,TypeError):
            continue
        by_day[stamp]=max(km,by_day.get(stamp,0))
    return sorted(by_day.items())[-6:]


def search_history(conn,uid,cid,query):
    """Unicode-aware literal substring search, bounded to last 500 entries."""
    needle=query.casefold()
    rows=conn.execute("""SELECT kind,id,stamp,summary FROM (
          SELECT 's' kind,id,date stamp,coalesce(title,'')||' '||coalesce(details,'') summary FROM service_records
          WHERE user_id=? AND car_id=?
          UNION ALL SELECT 'd',id,created_at,coalesce(symptoms,'') FROM diagnostics WHERE user_id=? AND car_id=?
        ) ORDER BY stamp DESC,id DESC LIMIT 500""",(uid,cid,uid,cid))
    return [(kind,rid,stamp,summary) for kind,rid,stamp,summary in rows if needle in summary.casefold()][:10]


def log_failure(conn,kind):
    if kind not in HEALTH_KINDS:
        return
    date=day()
    conn.execute("""INSERT INTO operation_health VALUES(?,?,1)
        ON CONFLICT(day,kind) DO UPDATE SET failures=failures+1""",(date,kind))
    conn.execute("DELETE FROM operation_health WHERE day<?",((datetime.now(timezone.utc)-timedelta(days=30)).date().isoformat(),))


def notice_candidates(conn,now):
    return conn.execute("""SELECT h.kind,h.failures,h.day FROM operation_health h
        LEFT JOIN health_notices n ON n.kind=h.kind
        WHERE h.day=? AND h.failures>=3 AND
        (n.kind IS NULL OR (n.last_sent<=? AND (n.day<>h.day OR h.failures>n.observed)))""",
        (day(),now-3600)).fetchall()


def record_notice(conn,kind,failures,date,now):
    conn.execute("""INSERT INTO health_notices VALUES(?,?,?,?)
        ON CONFLICT(kind) DO UPDATE SET last_sent=excluded.last_sent,observed=excluded.observed,day=excluded.day""",
        (kind,now,failures,date))


# Guidance is intentionally conservative and model-independent. Sources:
# NHTSA recall lookup (US scope), owner handbook, NHTSA tire/road safety resources.
INDICATORS = {
    "oil":("🛢 Давление масла","Oil pressure",
           "Если предупреждение остаётся при работающем двигателе, безопасно остановись, заглуши двигатель и вызови помощь. Не запускай его снова до проверки.",
           "If the warning remains with the engine running, pull over safely, shut it off and get assistance. Do not restart before inspection."),
    "brakes":("🔴 Тормоза","Brake warning",
           "Если предупреждение появляется в движении, особенно с изменением торможения, безопасно остановись и обратись за помощью.",
           "If the warning appears while driving, particularly with changed braking, stop safely and get assistance."),
    "temp":("🌡 Температура","Temperature",
            "При признаках перегрева безопасно остановись и выключи двигатель. Не открывай горячую систему охлаждения; обратись за помощью.",
            "If overheating is indicated, stop safely and shut off the engine. Do not open the hot cooling system; get assistance."),
    "check":("🟠 Check Engine","Check engine",
             "Считай код сканером. Мигающий индикатор, сильная вибрация или потеря тяги требуют безопасной остановки и профессиональной проверки.",
             "Read the diagnostic code. A flashing warning, severe vibration or loss of power calls for a safe stop and professional inspection."),
    "battery":("🔋 Зарядка","Charging system",
               "Предупреждение при работающем двигателе может означать сбой зарядки. Остановись в безопасном месте и сверься с инструкцией авто; обратись за помощью.",
               "A warning with the engine running may indicate a charging fault. Stop safely, consult the vehicle handbook and get assistance."),
    "tires":("🛞 Давление шин","Tire pressure",
             "Проверь шины и давление в безопасном месте по наклейке или инструкции машины. При видимом повреждении или потере давления не продолжай движение.",
             "Check tires and pressures safely using the vehicle label or manual. Do not continue with visible damage or loss of pressure."),
    "airbag":("💺 Airbag / SRS","Airbag / SRS",
              "Система защиты может работать неправильно. Не разбирай подушки или проводку самостоятельно; организуй профессиональную проверку.",
              "The restraint system may not work correctly. Do not dismantle airbags or wiring; arrange professional inspection."),
}
CHECKLISTS = {
    "buy": ("Покупка подержанного авто","Used car inspection",[
        ("Сверь VIN и документы, проверь владельца и историю по официальным реестрам своей страны.","Match VIN and documents; verify ownership and history through official local records."),
        ("Сравни подтверждённые записи пробега и обслуживания.","Compare documented mileage and service records."),
        ("Осмотри кузов, коррозию, шины и видимые повреждения при хорошем освещении.","Inspect body, corrosion, tires and visible damage in good light."),
        ("Проверь предупреждения на панели и запроси диагностику сканером.","Check dashboard warnings and request a diagnostic scan."),
        ("Закажи независимый осмотр перед оплатой. Не проводи тест-драйв при опасных симптомах.","Arrange an independent pre-purchase inspection; do not test-drive with dangerous symptoms."),
        ("Уточни открытые отзывные кампании у производителя или в официальном реестре региона.","Check open recalls with the manufacturer or the official regional register."),
    ]),
    "winter": ("Подготовка к зиме","Winter preparation",[
        ("Сверь допустимые шины, давление и требования своего региона.","Check approved tires, pressures and local requirements."),
        ("Проверь аккумулятор, систему зарядки и состояние щёток.","Check battery, charging system and wipers."),
        ("Проверь подходящую омывающую и охлаждающую жидкости по инструкции.","Check washer and coolant suitability against the manual."),
        ("Проверь освещение, обогрев и необходимые принадлежности для дороги.","Check lights, heating and roadside supplies."),
    ]),
    "summer": ("Подготовка к лету","Summer preparation",[
        ("Проверь шины, давление и состояние тормозов в сервисе.","Check tires, pressures and have brakes inspected."),
        ("Проверь охлаждение и утечки; не открывай горячую систему.","Check cooling and leaks; never open a hot cooling system."),
        ("Проверь кондиционер, освещение и стеклоочистители.","Check A/C, lighting and wipers."),
        ("Сверь сроки ТО и предстоящий пробег с рекомендациями производителя.","Compare service due dates and expected mileage with the owner's manual."),
    ]),
    "trip": ("Перед дальней поездкой","Before a long trip",[
        ("Проверь сроки ТО, шины и давление по инструкции.","Check service dates, tires and pressures against the manual."),
        ("Проверь свет, щётки, багаж и документы.","Check lights, wipers, luggage and documents."),
        ("Запланируй остановки, связь и способ вызвать дорожную помощь.","Plan rest stops, communication and roadside assistance."),
        ("Если есть опасные симптомы, отложи поездку до осмотра.","If there are dangerous symptoms, postpone the trip until inspection."),
    ]),
}


def vin_garage_fields(fields,complete):
    """Use only fully decoded, concrete specs; no VIN or identifiers."""
    import re
    if not complete:
        return None
    data=dict(fields)
    make=(data.get("Марка / Make") or "").strip()
    model=(data.get("Модель / Model") or "").strip()
    year=(data.get("Год / Year") or "").strip()
    if not (make and model and re.fullmatch(r"[0-9]{4}",year) and 1950<=int(year)<=datetime.now(timezone.utc).year+1):
        return None
    if any(len(x)>100 or re.search(r"[\x00-\x1f<>]|\b(?:unknown|not applicable|other|n/a)\b",x,re.I) for x in (make,model)):
        return None
    # Engine and mileage deliberately left to the owner; VIN never stored.
    return {"name":(make+" "+model)[:120],"make":make,"model":model,"year":year}
