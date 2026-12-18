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


def find_vehicle_issues(
    db_path: str | Path, car: Any, symptoms: str, limit: int = 5
) -> list[dict]:
    """Ищет подтверждённые записи по авто; не возвращает записи других моделей."""
    make = str(car["make"] or "").strip()
    model = str(car["model"] or "").strip()
    if not make or not model:
        return []

    year_text = str(car["year"] or "").strip()
    year_match = re.search(r"\\d{4}", year_text)
    year = int(year_match.group()) if year_match else None
    engine = _norm(car["engine"])
    symptom_words = {
        word for word in re.findall(r"[a-zа-я0-9]{4,}", str(symptoms or "").lower())
    }
    rows: list[dict] = []

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        candidates = conn.execute(
            """SELECT * FROM vehicle_issues
               WHERE lower(make)=lower(?) AND lower(model)=lower(?) AND status='active'
               ORDER BY CASE evidence_type
                   WHEN 'recall' THEN 0 WHEN 'tsb' THEN 1
                   WHEN 'manufacturer' THEN 2 ELSE 3 END,
                   updated_at DESC
               LIMIT 100""",
            (make, model),
        ).fetchall()

    for row in candidates:
        item = dict(row)
        if year is not None:
            if item["year_from"] is not None and year < item["year_from"]:
                continue
            if item["year_to"] is not None and year > item["year_to"]:
                continue
        if item["engine"] and engine and _norm(item["engine"]) not in engine:
            continue
        searchable = " ".join(
            str(item.get(key) or "")
            for key in ("component", "symptoms", "known_issue", "likely_causes")
        ).lower()
        overlap = len(symptom_words.intersection(
            set(re.findall(r"[a-zа-я0-9]{4,}", searchable))
        ))
        item["_score"] = overlap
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
    return "\\n".join(parts)
