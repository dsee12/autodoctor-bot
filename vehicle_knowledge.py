"""Слой знаний о типичных неисправностях автомобилей.

В таблицу попадают только проверяемые записи с источником. Пустая база
нормальна: модуль не генерирует и не придумывает неисправности.
"""
import re
import sqlite3
from pathlib import Path
from typing import Any


def _norm(value: Any) -> str:
    return re.sub(r"[^a-zа-я0-9]+", "", str(value or "").lower())


def init_vehicle_knowledge(conn: sqlite3.Connection) -> None:
    """Безопасно создаёт отдельную таблицу; существующие таблицы не меняет."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS vehicle_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            make TEXT NOT NULL,
            model TEXT NOT NULL,
            year_from INTEGER,
            year_to INTEGER,
            engine TEXT DEFAULT '',
            transmission TEXT DEFAULT '',
            market TEXT DEFAULT '',
            component TEXT NOT NULL,
            symptoms TEXT NOT NULL,
            known_issue TEXT NOT NULL,
            likely_causes TEXT DEFAULT '',
            checks TEXT DEFAULT '',
            evidence_type TEXT NOT NULL,
            source_title TEXT NOT NULL,
            source_url TEXT NOT NULL,
            source_date TEXT DEFAULT '',
            confidence TEXT NOT NULL DEFAULT 'limited',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_vehicle_issues_lookup
           ON vehicle_issues(make, model, year_from, year_to, status)"""
    )


# Словари понятий помогают сопоставлять русское описание водителя
# с немецкими формулировками официальных кампаний KBA.
_SYNONYM_GROUPS = (
    {"ремень", "ремни", "ремня", "ремнем", "ремням", "gurt", "gurte", "gurtband", "sicherheitsgurt", "sicherheitsgurte", "sicherheitsgurtband", "gurtschloss", "gurtverschluss", "seatbelt", "seatbelts", "sicherheitsgurtschloss"},
    {"замок", "защелка", "застежка", "фиксируется", "расстегивается", "verschluss", "schloss", "buckle", "locking"},
    {"тормоз", "тормоза", "тормозной", "bremsen", "bremse", "bremsanlage", "brake", "brakes"},
    {"руль", "рулевое", "руления", "lenkung", "lenkrad", "steering"},
    {"подушка", "подушки", "airbag", "airbags"},
    {"двигатель", "мотор", "двигателя", "motor", "engine"},
    {"топливо", "бензин", "дизель", "топливный", "kraftstoff", "fuel", "diesel", "benzin"},
    {"проводка", "провод", "провода", "короткое", "замыкание", "kabel", "kabelbaum", "kurzschluss", "elektrik", "wiring"},
    {"шаровая", "опора", "подвеска", "kugelgelenk", "tragge", "suspension", "balljoint"},
    {"дверь", "двери", "дверной", "tuer", "tur", "schiebetuer", "door", "doors"},
    {"перегрев", "температура", "горячий", "ueberhitzung", "uberhitzung", "overheating", "temperature"},
    {"пожар", "возгорание", "огонь", "brand", "feuer", "fire"},
    {"колесо", "колеса", "шина", "шины", "reifen", "rad", "wheel", "tire", "tyre"},
)
_SYNONYM_LOOKUP = {word: group for group in _SYNONYM_GROUPS for word in group}


def _search_terms(value: Any) -> set[str]:
    """Токены и их русские/немецкие/английские автомобильные эквиваленты."""
    words = set(re.findall(r"[a-zа-яё0-9]{4,}", str(value or "").lower()))
    expanded = set(words)
    for word in words:
        expanded.update(_SYNONYM_LOOKUP.get(word, ()))
    return expanded


def find_vehicle_issues(
    db_path: str | Path, car: Any, symptoms: str, limit: int = 5
) -> list[dict]:
    """Ищет подтверждённые записи по авто; не возвращает записи других моделей."""
    make = str(car["make"] or "").strip()
    model = str(car["model"] or "").strip()
    if not make or not model:
        return []

    year_text = str(car["year"] or "").strip()
    year_match = re.search(r"\d{4}", year_text)
    year = int(year_match.group()) if year_match else None
    engine = _norm(car["engine"])
    symptom_words = _search_terms(symptoms)
    rows: list[dict] = []

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        # Встроенная lower() в SQLite не меняет регистр кириллицы.
        conn.create_function("casefold", 1, str.casefold)
        candidates = conn.execute(
            """SELECT * FROM vehicle_issues
               WHERE casefold(make)=? AND casefold(model)=? AND status='active'
                 AND (? IS NULL OR year_from IS NULL OR year_from <= ?)
                 AND (? IS NULL OR year_to IS NULL OR year_to >= ?)
               ORDER BY CASE evidence_type
                   WHEN 'recall' THEN 0 WHEN 'tsb' THEN 1
                   WHEN 'manufacturer' THEN 2 ELSE 3 END,
                   updated_at DESC""",
            (make.casefold(), model.casefold(), year, year, year, year),
        ).fetchall()

    for row in candidates:
        item = dict(row)
        if item["engine"] and engine and _norm(item["engine"]) not in engine:
            continue
        # Название узла и признаки важнее общего описания кампании.
        component_terms = _search_terms(item.get("component"))
        symptom_terms = _search_terms(item.get("symptoms"))
        issue_terms = _search_terms(item.get("known_issue"))
        cause_terms = _search_terms(item.get("likely_causes"))
        score = (
            4 * len(symptom_words & component_terms)
            + 3 * len(symptom_words & symptom_terms)
            + 2 * len(symptom_words & issue_terms)
            + len(symptom_words & cause_terms)
        )
        # Не передаём модели отзывные кампании, не связанные с описанным симптомом.
        if score <= 0:
            continue
        item["_score"] = score
        rows.append(item)

    rows.sort(key=lambda item: (item["_score"], item["updated_at"]), reverse=True)
    return rows[:max(1, min(int(limit), 10))]


def format_vehicle_issues(issues: list[dict]) -> str:
    """Формирует компактный контекст для модели, сохраняя тип и источник."""
    if not issues:
        return ""
    parts = []
    for item in issues:
        years = ""
        if item.get("year_from") or item.get("year_to"):
            years = f"; годы: {item.get('year_from') or 'не указано'}–{item.get('year_to') or 'не указано'}"
        parts.append(
            f"- {item['make']} {item['model']}{years}; рынок: {item.get('market') or 'не указан'}; "
            f"узел: {item['component']}. Сведения: {item['known_issue']}. "
            f"Признаки: {item['symptoms']}. Возможные причины: {item.get('likely_causes') or 'не указаны'}. "
            f"Проверки: {item.get('checks') or 'не указаны'}. "
            f"Тип источника: {item['evidence_type']}; источник: {item['source_title']} "
            f"({item['source_url']}); дата: {item.get('source_date') or 'не указана'}; "
            f"уровень подтверждения: {item['confidence']}."
        )
    return "\n".join(parts)
