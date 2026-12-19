"""Private additions: fuel, estimates, repair feedback, referrals, and opt-in news.
All storage functions receive an existing SQLite connection. Never send live
messages or disclose history here; the bot layer enforces private chat access.
"""
from decimal import Decimal
import re
import secrets
from datetime import datetime, timezone

CURRENCIES = {"RUB", "EUR", "USD"}
REWARD = 3
MAX_REWARDS = 10
OUTCOMES = {"fixed": "Устранено", "partial": "Частично устранено", "unfixed": "Не устранено"}
MAX_KM = 3_000_000


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS fuel_records(
          id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
          car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,
          km INTEGER NOT NULL CHECK(km BETWEEN 0 AND 3000000),
          ml INTEGER NOT NULL CHECK(ml BETWEEN 1 AND 1000000),
          cost_minor INTEGER NOT NULL CHECK(cost_minor>=0),
          currency TEXT NOT NULL CHECK(currency IN ('RUB','EUR','USD')),
          full INTEGER NOT NULL CHECK(full IN (0,1)), created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS fuel_owner_car ON fuel_records(uid,car_id,id);
        CREATE TABLE IF NOT EXISTS repair_feedback(
          diagnosis_id INTEGER PRIMARY KEY REFERENCES diagnostics(id) ON DELETE CASCADE,
          uid INTEGER NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN ('fixed','partial','unfixed')),
          note TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS referral_accounts(
          uid INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
          balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0),
          earned INTEGER NOT NULL DEFAULT 0 CHECK(earned BETWEEN 0 AND 10));
        CREATE TABLE IF NOT EXISTS referral_invites(
          invitee INTEGER PRIMARY KEY, inviter INTEGER NOT NULL REFERENCES referral_accounts(uid),
          created TEXT NOT NULL, outcome INTEGER DEFAULT NULL
            CHECK(outcome IS NULL OR outcome IN (0,1)), CHECK(invitee<>inviter));
        CREATE INDEX IF NOT EXISTS referral_inviter ON referral_invites(inviter,outcome);
        CREATE TABLE IF NOT EXISTS news_subscriptions(
          uid INTEGER PRIMARY KEY, opted_in INTEGER NOT NULL CHECK(opted_in IN (0,1)),
          updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS broadcasts(
          id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL,
          body TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('queued','done','canceled')),
          created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS broadcast_deliveries(
          job INTEGER NOT NULL REFERENCES broadcasts(id) ON DELETE CASCADE,
          uid INTEGER NOT NULL, status TEXT NOT NULL
            CHECK(status IN ('pending','sending','sent','failed','skipped','unknown')),
          PRIMARY KEY(job,uid));
        CREATE INDEX IF NOT EXISTS broadcast_pending ON broadcast_deliveries(job,status,uid);
    """)
    # A previous process may have crashed after Telegram accepted the message.
    # Do not automatically resend uncertain deliveries.
    conn.execute("UPDATE broadcast_deliveries SET status='unknown' WHERE status='sending'")
    conn.execute("""UPDATE broadcasts SET status='done' WHERE status='queued'
        AND NOT EXISTS(SELECT 1 FROM broadcast_deliveries d WHERE d.job=broadcasts.id
                       AND d.status IN ('pending','sending'))""")


def owned_car(conn, uid, car_id):
    return conn.execute("SELECT * FROM cars WHERE user_id=? AND id=?", (uid, car_id)).fetchone()


def decimal_units(raw, places, max_value, allow_zero=True):
    if not re.fullmatch(r"[0-9]{1,9}(?:[.,][0-9]{1," + str(places) + r"})?", raw):
        raise ValueError("number")
    value = Decimal(raw.replace(",", "."))
    if value > max_value or value < 0 or (not allow_zero and value == 0):
        raise ValueError("range")
    return int(value * (10 ** places))


def parse_fuel(text):
    """Odometer, litres, total payment, currency, full/partial."""
    parts = (text or "").upper().split()
    if len(parts) != 5 or not re.fullmatch(r"[0-9]{1,7}", parts[0]):
        raise ValueError("format")
    km = int(parts[0])
    if km > MAX_KM or parts[3] not in CURRENCIES:
        raise ValueError("range")
    ml = decimal_units(parts[1], 3, Decimal(1000), allow_zero=False)
    cost = decimal_units(parts[2], 2, Decimal(100000000))
    if parts[4] not in ("ПОЛНЫЙ", "ЧАСТИЧНО"):
        raise ValueError("full")
    return km, ml, cost, parts[3], int(parts[4] == "ПОЛНЫЙ")


def add_fuel(conn, uid, car_id, values):
    car = owned_car(conn, uid, car_id)
    if not car:
        return "missing"
    km, ml, cost, currency, full = values
    last = conn.execute("SELECT km FROM fuel_records WHERE uid=? AND car_id=? ORDER BY id DESC LIMIT 1",
                        (uid, car_id)).fetchone()
    if last and km < last[0]:
        return "odometer"
    conn.execute("""INSERT INTO fuel_records(uid,car_id,km,ml,cost_minor,currency,full,created)
                    VALUES(?,?,?,?,?,?,?,?)""", (uid, car_id, km, ml, cost, currency, full, stamp()))
    mileage = re.sub(r"\D", "", str(car["mileage"] or ""))
    if not mileage or int(mileage) < km:
        conn.execute("UPDATE cars SET mileage=? WHERE id=? AND user_id=?", (str(km), car_id, uid))
    return "ok"


def liters(ml):
    return f"{Decimal(ml)/1000:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def fuel_summary(conn, uid, car_id):
    if not owned_car(conn, uid, car_id):
        return None
    count, ml = conn.execute("SELECT COUNT(*),COALESCE(SUM(ml),0) FROM fuel_records WHERE uid=? AND car_id=?",
                             (uid, car_id)).fetchone()
    costs = conn.execute("SELECT currency,SUM(cost_minor) FROM fuel_records WHERE uid=? AND car_id=? GROUP BY currency",
                         (uid, car_id)).fetchall()
    rows = conn.execute("SELECT * FROM fuel_records WHERE uid=? AND car_id=? ORDER BY id DESC LIMIT 5",
                        (uid, car_id)).fetchall()
    full = conn.execute("""SELECT id,km FROM fuel_records WHERE uid=? AND car_id=? AND full=1
                           ORDER BY id DESC LIMIT 2""", (uid, car_id)).fetchall()
    consumption = None
    if len(full) == 2 and full[0]["km"] > full[1]["km"]:
        # Start with a full tank. Count every subsequent fill, including the final full one.
        total_ml = conn.execute("""SELECT SUM(ml) FROM fuel_records WHERE uid=? AND car_id=? AND id>? AND id<=?""",
                                 (uid, car_id, full[1]["id"], full[0]["id"])).fetchone()[0]
        consumption = float(Decimal(total_ml) / Decimal(10 * (full[0]["km"]-full[1]["km"])))
    return {"count": count, "ml": ml, "costs": costs, "recent": rows, "consumption": consumption}


def delete_last_fuel(conn, uid, car_id, record_id):
    if not owned_car(conn, uid, car_id):
        return False
    return conn.execute("""DELETE FROM fuel_records WHERE id=? AND uid=? AND car_id=?
        AND id=(SELECT MAX(id) FROM fuel_records WHERE uid=? AND car_id=?)""",
        (record_id, uid, car_id, uid, car_id)).rowcount == 1


def parse_estimate(text):
    """Currency + parts min-max + labor min-max; single amounts are accepted."""
    parts = (text or "").upper().replace("–", "-").split()
    if len(parts) != 3 or parts[0] not in CURRENCIES:
        raise ValueError("format")
    ranges = []
    for token in parts[1:]:
        bounds = token.split("-")
        if len(bounds) not in (1, 2):
            raise ValueError("range")
        lo = decimal_units(bounds[0], 2, Decimal(100000000))
        hi = decimal_units(bounds[-1], 2, Decimal(100000000))
        if hi < lo:
            raise ValueError("range")
        ranges.append((lo, hi))
    return parts[0], ranges[0], ranges[1]


def diagnosis_owner(conn, uid, diag_id):
    return conn.execute("""SELECT d.*,c.name,c.make,c.model FROM diagnostics d JOIN cars c ON c.id=d.car_id
        WHERE d.id=? AND d.user_id=? AND c.user_id=?""", (diag_id, uid, uid)).fetchone()


def set_feedback(conn, uid, diag_id, outcome, note=None):
    if outcome not in OUTCOMES or not diagnosis_owner(conn, uid, diag_id):
        return False
    if note is None:
        conn.execute("""INSERT INTO repair_feedback(diagnosis_id,uid,outcome,updated) VALUES(?,?,?,?)
            ON CONFLICT(diagnosis_id) DO UPDATE SET outcome=excluded.outcome,note='',updated=excluded.updated""",
            (diag_id, uid, outcome, stamp()))
    else:
        conn.execute("""INSERT INTO repair_feedback VALUES(?,?,?,?,?)
            ON CONFLICT(diagnosis_id) DO UPDATE SET outcome=excluded.outcome,note=excluded.note,updated=excluded.updated""",
            (diag_id, uid, outcome, note[:600], stamp()))
    return True


def feedback(conn, uid, diag_id):
    if not diagnosis_owner(conn, uid, diag_id):
        return None
    return conn.execute("SELECT outcome,note,updated FROM repair_feedback WHERE diagnosis_id=? AND uid=?",
                        (diag_id, uid)).fetchone()


def account(conn, uid):
    row = conn.execute("SELECT * FROM referral_accounts WHERE uid=?", (uid,)).fetchone()
    if row:
        return row
    for _ in range(5):
        code = secrets.token_hex(8)
        conn.execute("INSERT OR IGNORE INTO referral_accounts(uid,code) VALUES(?,?)", (uid, code))
        row = conn.execute("SELECT * FROM referral_accounts WHERE uid=?", (uid,)).fetchone()
        if row:
            return row
    raise RuntimeError("referral code generation")


def register_visitor(conn, uid, message_text):
    """Create one visitor and accept ref code only on first-ever private interaction."""
    fresh = conn.execute("INSERT OR IGNORE INTO visitors(uid) VALUES(?)", (uid,)).rowcount == 1
    if not fresh:
        return False
    match = re.fullmatch(r"/start(?:@\w+)?\s+ref_([0-9a-f]{16})", (message_text or "").strip(), re.I)
    if not match:
        return False
    inviter = conn.execute("SELECT uid FROM referral_accounts WHERE code=?", (match.group(1).lower(),)).fetchone()
    if not inviter or inviter[0] == uid:
        return False
    conn.execute("INSERT OR IGNORE INTO referral_invites(invitee,inviter,created) VALUES(?,?,?)",
                 (uid, inviter[0], stamp()))
    return True


def grant_referral(conn, invitee):
    """Call only inside successful diagnostic transaction; once per invitee."""
    row = conn.execute("SELECT inviter FROM referral_invites WHERE invitee=? AND outcome IS NULL",
                       (invitee,)).fetchone()
    if not row:
        return False
    awarded = conn.execute("""UPDATE referral_accounts SET earned=earned+1,balance=balance+?
                               WHERE uid=? AND earned<?""", (REWARD, row[0], MAX_REWARDS)).rowcount == 1
    conn.execute("UPDATE referral_invites SET outcome=? WHERE invitee=? AND outcome IS NULL",
                 (int(awarded), invitee))
    return awarded


def bonus_balance(conn, uid):
    row = conn.execute("SELECT balance FROM referral_accounts WHERE uid=?", (uid,)).fetchone()
    return row[0] if row else 0


def spend_bonus(conn, uid):
    return conn.execute("UPDATE referral_accounts SET balance=balance-1 WHERE uid=? AND balance>0",
                        (uid,)).rowcount == 1


def opt_news(conn, uid, enabled):
    conn.execute("""INSERT INTO news_subscriptions VALUES(?,?,?)
        ON CONFLICT(uid) DO UPDATE SET opted_in=excluded.opted_in,updated=excluded.updated""",
        (uid, int(enabled), stamp()))


def news_enabled(conn, uid):
    row = conn.execute("SELECT opted_in FROM news_subscriptions WHERE uid=?", (uid,)).fetchone()
    return bool(row and row[0])


def news_count(conn):
    return conn.execute("SELECT COUNT(*) FROM news_subscriptions WHERE opted_in=1").fetchone()[0]


def create_broadcast(conn, owner, body, max_count=None):
    """Call under BEGIN IMMEDIATE after an owner preview confirmation."""
    if conn.execute("SELECT 1 FROM broadcasts WHERE status='queued'").fetchone():
        return None
    # Audience is captured at confirmation; delivery also rechecks opt-in.
    count = news_count(conn)
    if max_count is not None and count > max_count:
        return -1
    if not count:
        return 0
    job = conn.execute("INSERT INTO broadcasts(owner,body,status,created) VALUES(?,?,'queued',?)",
                       (owner, body, stamp())).lastrowid
    conn.execute("""INSERT INTO broadcast_deliveries(job,uid,status)
                 SELECT ?,uid,'pending' FROM news_subscriptions WHERE opted_in=1""", (job,))
    return job


def broadcast_stats(conn, owner, limit=5):
    rows = conn.execute("SELECT id,status,created FROM broadcasts WHERE owner=? ORDER BY id DESC LIMIT ?",
                        (owner, limit)).fetchall()
    return [(row, dict(conn.execute("SELECT status,COUNT(*) FROM broadcast_deliveries WHERE job=? GROUP BY status",
                                   (row["id"],)))) for row in rows]


def cancel_broadcast(conn, owner, job):
    changed = conn.execute("UPDATE broadcasts SET status='canceled' WHERE id=? AND owner=? AND status='queued'",
                           (job, owner)).rowcount == 1
    if changed:
        conn.execute("UPDATE broadcast_deliveries SET status='skipped' WHERE job=? AND status='pending'", (job,))
    return changed


def next_delivery(conn, owner):
    return conn.execute("""SELECT b.id AS job,b.body,d.uid FROM broadcasts b
        JOIN broadcast_deliveries d ON d.job=b.id WHERE b.owner=? AND b.status='queued'
        AND d.status='pending' ORDER BY b.id,d.uid LIMIT 1""", (owner,)).fetchone()


def claim_delivery(conn, owner, job, uid):
    if not news_enabled(conn, uid):
        conn.execute("UPDATE broadcast_deliveries SET status='skipped' WHERE job=? AND uid=? AND status='pending'",
                     (job,uid))
        complete_job(conn,job)
        return False
    return conn.execute("""UPDATE broadcast_deliveries SET status='sending' WHERE job=? AND uid=? AND status='pending'
        AND EXISTS(SELECT 1 FROM broadcasts WHERE id=? AND owner=? AND status='queued')""",
        (job,uid,job,owner)).rowcount == 1


def complete_job(conn, job):
    conn.execute("""UPDATE broadcasts SET status='done' WHERE id=? AND status='queued'
        AND NOT EXISTS(SELECT 1 FROM broadcast_deliveries WHERE job=? AND status IN ('pending','sending'))""",
        (job,job))


def finish_delivery(conn, job, uid, status):
    if status not in ("sent","failed","skipped","unknown","pending"):
        raise ValueError("status")
    conn.execute("UPDATE broadcast_deliveries SET status=? WHERE job=? AND uid=? AND status='sending'",
                 (status,job,uid))
    complete_job(conn,job)


def parse_estimate_budget(text):
    """Optional integer contingency percentage explicitly supplied by the user."""
    tokens=(text or "").split()
    reserve=0
    if len(tokens)==4:
        if not re.fullmatch(r"(?:[0-9]|[1-9][0-9]|100)%",tokens[-1]):
            raise ValueError("reserve")
        reserve=int(tokens.pop()[:-1])
    currency,parts,labor=parse_estimate(" ".join(tokens))
    return currency,parts,labor,reserve


def budget_with_reserve(total,reserve):
    if not isinstance(reserve,int) or isinstance(reserve,bool) or not 0<=reserve<=100:
        raise ValueError("reserve")
    # Round up to the nearest minor unit, using integers only.
    return tuple((amount*(100+reserve)+99)//100 for amount in total)
