"""Small, opt-in library of numeric audio measurements. No audio files, VIN,
free-text repair notes or user profile data are copied into the library.
Labels are owner-reported repairs, not verified expert ground truth."""
import json
import math
import time
from sound_diagnostics import checked_profile, patterns, contexts, NAMES

LABELS={
    "belt":"Ремень / ролики",
    "brakes":"Тормозная система",
    "engine":"Двигатель",
    "wheel":"Колесо / ступица",
    "suspension":"Подвеска / рулевое",
    "exhaust":"Выхлоп",
    "transmission":"Коробка / сцепление",
    "other":"Другая причина",
}
VERSION=2


def init(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS sound_features(
      diagnosis_id INTEGER PRIMARY KEY REFERENCES diagnostics(id) ON DELETE CASCADE,
      version INTEGER NOT NULL, features TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS sound_shares(
      diagnosis_id INTEGER PRIMARY KEY REFERENCES sound_features(diagnosis_id) ON DELETE CASCADE,
      label TEXT NOT NULL, consent_at INTEGER NOT NULL);
    CREATE TRIGGER IF NOT EXISTS sound_feedback_changed AFTER UPDATE OF outcome ON repair_feedback
      WHEN OLD.outcome<>NEW.outcome BEGIN DELETE FROM sound_shares WHERE diagnosis_id=OLD.diagnosis_id; END;
    CREATE TRIGGER IF NOT EXISTS sound_feedback_deleted AFTER DELETE ON repair_feedback
      BEGIN DELETE FROM sound_shares WHERE diagnosis_id=OLD.diagnosis_id; END;
    """)


def safe_features(features):
    if not isinstance(features,dict) or features.get("version")!=VERSION:
        return None
    keys={"duration":(2,20),"low":(0,100),"mid":(0,100),"high":(0,100),
          "peak":(0,8000),"stability":(0,1),"flatness":(0,1),
          "modulation":(0,20),"transient_rate":(0,100),"relative_level_db":(-100,0)}
    result={"version":VERSION}
    for key,(low,high) in keys.items():
        value=features.get(key)
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:
            return None
        result[key]=round(value,3)
    if abs(result["low"]+result["mid"]+result["high"]-100)>0.3:
        return None
    profile=checked_profile(features.get("profile"))
    if profile:
        result["profile"]=profile
    return result


def pack(features):
    result=safe_features(features)
    return json.dumps(result,separators=(",",":"),allow_nan=False) if result else None


def unpack(raw):
    try:
        return safe_features(json.loads(raw))
    except (ValueError,TypeError):
        return None


def save(conn,did,features):
    value=pack(features)
    if not value:
        return False
    conn.execute("INSERT INTO sound_features VALUES(?,?,?)",(did,VERSION,value))
    return True


def previous(conn,uid,cid):
    row=conn.execute("""SELECT d.id,d.created_at,s.features FROM sound_features s JOIN diagnostics d ON d.id=s.diagnosis_id
            WHERE d.user_id=? AND d.car_id=? AND s.version=? ORDER BY d.id DESC LIMIT 1""",(uid,cid,VERSION)).fetchone()
    if not row:
        return None
    features=unpack(row[2])
    return (row[0],row[1],features) if features else None


def comparison(features,older):
    current=safe_features(features)
    if not current or not older:
        return ""
    did,stamp,prev=older
    if not prev:
        return ""
    lines=[f"Сравнение с твоей предыдущей записью №{did} ({str(stamp)[:10]}):"]
    for key,label in (("low","низкие"),("mid","средние"),("high","высокие")):
        change=current[key]-prev[key]
        if abs(change)>=10:
            lines.append(f"• {label.capitalize()} частоты: {change:+.0f} п.п. доли энергии.")
    if current["stability"]>=.55 and prev["stability"]>=.55 and abs(current["peak"]-prev["peak"])>=40:
        lines.append(f"• Устойчивый тон: {prev['peak']:.0f} → {current['peak']:.0f} Гц.")
    if len(lines)==1:
        lines.append("Выраженной разницы по выбранным спектральным признакам не выделено.")
    lines.append("Сравнение условное: положение микрофона, обороты и фон могут различаться. Это не доказательство ремонта или неисправности.")
    return "\n".join(lines)


def state(conn,uid,did):
    return conn.execute("""SELECT d.id,d.created_at,d.car_id,coalesce(f.outcome,'') outcome,s.label
       FROM diagnostics d JOIN sound_features a ON a.diagnosis_id=d.id
       LEFT JOIN repair_feedback f ON f.diagnosis_id=d.id AND f.uid=d.user_id
       LEFT JOIN sound_shares s ON s.diagnosis_id=d.id WHERE d.user_id=? AND d.id=?""",(uid,did)).fetchone()


def share(conn,uid,did,label):
    row=state(conn,uid,did)
    if not row or row["outcome"]!="fixed" or label not in LABELS:
        return False
    conn.execute("""INSERT INTO sound_shares VALUES(?,?,?) ON CONFLICT(diagnosis_id)
        DO UPDATE SET label=excluded.label,consent_at=excluded.consent_at""",(did,label,int(time.time())))
    return True


def revoke(conn,uid,did):
    return conn.execute("""DELETE FROM sound_shares WHERE diagnosis_id=? AND EXISTS(
         SELECT 1 FROM diagnostics WHERE id=? AND user_id=?)""",(did,did,uid)).rowcount==1


def revoke_all(conn,uid):
    return conn.execute("DELETE FROM sound_shares WHERE diagnosis_id IN (SELECT id FROM diagnostics WHERE user_id=?)",(uid,)).rowcount


def list_owned(conn,uid):
    return conn.execute("""SELECT d.id,d.created_at,c.name,c.make,c.model,coalesce(f.outcome,'') outcome,s.label
       FROM sound_features a JOIN diagnostics d ON d.id=a.diagnosis_id JOIN cars c ON c.id=d.car_id
       LEFT JOIN repair_feedback f ON f.diagnosis_id=d.id AND f.uid=d.user_id
       LEFT JOIN sound_shares s ON s.diagnosis_id=d.id WHERE d.user_id=? AND c.user_id=?
       ORDER BY d.id DESC LIMIT 12""",(uid,uid)).fetchall()


def aggregate(conn):
    # Only aggregate counts, never individual audio or identity. No training
    # or diagnosis is inferred; suppress small per-label groups.
    rows=conn.execute("""SELECT s.label,COUNT(*),COUNT(DISTINCT d.user_id) FROM sound_shares s
      JOIN diagnostics d ON d.id=s.diagnosis_id JOIN repair_feedback f ON f.diagnosis_id=d.id
      WHERE f.outcome='fixed' AND f.uid=d.user_id GROUP BY s.label""").fetchall()
    return [(label,records,owners) for label,records,owners in rows if label in LABELS and owners>=5]


def personal_repair_match(conn,uid,cid,features,symptoms):
    """Only private, recent owner-reported cases from THIS car.
    Require comparable observed circumstances and acoustic patterns.
    No pooled training, confidence percentages, or extrapolation to other cars."""
    current=safe_features(features)
    context=contexts(symptoms)
    flags=set(patterns(current))
    if not current or not current.get("profile") or not context or "unclear" in flags:
        return ""
    rows=conn.execute("""SELECT d.id,d.created_at,d.symptoms,a.features,f.note
       FROM diagnostics d JOIN cars c ON c.id=d.car_id AND c.user_id=d.user_id
       JOIN sound_features a ON a.diagnosis_id=d.id
       JOIN repair_feedback f ON f.diagnosis_id=d.id AND f.uid=d.user_id
       WHERE d.user_id=? AND d.car_id=? AND f.outcome='fixed'
       ORDER BY d.id DESC LIMIT 20""",(uid,cid)).fetchall()
    for did,stamp,description,raw,note in rows:
        prior=unpack(raw)
        if not prior or not prior.get("profile") or contexts(description)!=context:
            continue
        if set(patterns(prior))!=flags:
            continue
        if max(abs(prior[k]-current[k]) for k in ("low","mid","high"))>12:
            continue
        a,b=current["profile"],prior["profile"]
        if abs(a["tone_hz"]-b["tone_hz"])>max(50,a["tone_hz"]*.20):
            continue
        if abs(a["impact_rate"]-b["impact_rate"])>max(.7,a["impact_rate"]*.35):
            continue
        return (f"Похожа по выбранным признакам и описанным условиям на твою запись №{did} ({str(stamp)[:10]}), "
                "где ты отметил устранение проблемы. Посмотри прежний результат ремонта в истории; "
                "это не подтверждает повторение той же неисправности.")
    return ""


def brief(features):
    f=safe_features(features)
    if not f:
        return ""
    out=f"Запись {f['duration']:g} с; доли энергии НЧ/СЧ/ВЧ {f['low']:.0f}/{f['mid']:.0f}/{f['high']:.0f}%."
    if f.get("profile"):
        out+=" Признаки: "+"; ".join(NAMES[k] for k in patterns(f))+"."
    if f["stability"]>=.55:
        out+=f" Устойчивый тон около {f['peak']:.0f} Гц."
    return out+" Это характеристики записи, не диагноз."
