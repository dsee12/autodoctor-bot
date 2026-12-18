"""Импорт официальных отзывных кампаний KBA из открытого CSV.

Без --apply выполняется только предварительный просмотр. Исторические записи
сохраняются в отдельной таблице vehicle_issues и не меняют другие данные.
"""
from __future__ import annotations

import argparse
import csv
import io
import sqlite3
from datetime import date

import requests

KBA_CSV_URL = "https://www.kba-online.de/rrdb/buerger/api/rueckruf/export?format=csv&type=cars"
TIMEOUT = (5, 60)


def fetch_rows() -> list[dict[str, str]]:
    response = requests.get(KBA_CSV_URL, timeout=TIMEOUT)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    text = response.text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    if not reader.fieldnames or "Marke" not in reader.fieldnames or "Modell" not in reader.fieldnames:
        raise ValueError("Не удалось распознать формат таблицы")
    return [
        {str(key or "").strip(): str(value or "").strip() for key, value in row.items()}
        for row in reader
    ]


def as_year(value: str) -> int | None:
    try:
        year = int(value.strip())
        return year if 1900 <= year <= 2100 else None
    except (TypeError, ValueError):
        return None


def import_rows(db_path: str, rows: list[dict[str, str]], apply: bool) -> tuple[int, int]:
    added = skipped = 0
    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(vehicle_issues)")}
        required = {
            "make", "model", "year_from", "year_to", "market", "component",
            "symptoms", "known_issue", "likely_causes", "checks", "evidence_type",
            "source_title", "source_url", "source_date", "confidence", "status",
        }
        if not required <= columns:
            raise RuntimeError("Таблица vehicle_issues не найдена или имеет другую структуру")

        for row in rows:
            make = row.get("Marke", "").strip()
            model = row.get("Modell", "").strip()
            reference = row.get("KBA-Referenznummer", "").strip()
            defect = row.get("Mangelbezeichnung", "").strip()
            description = row.get("Mangelbeschreibung", "").strip()
            measure = row.get("Beschreibung der Maßnahme", "").strip()
            title = row.get("Titel der Maßnahme", "").strip()
            if not make or not model or not reference or not (defect or description):
                skipped += 1
                continue

            source_title = f"KBA {reference}: {title or defect[:160]}"
            year_from = as_year(row.get("Produktionszeitraum von", ""))
            year_to = as_year(row.get("Produktionszeitraum bis", ""))
            if year_from and year_to and year_from > year_to:
                year_from, year_to = year_to, year_from
            source_date = row.get("Veröffentlichungsdatum", "").strip()
            if source_date:
                try:
                    date.fromisoformat(source_date)
                except ValueError:
                    source_date = ""

            exists = conn.execute(
                """SELECT 1 FROM vehicle_issues
                   WHERE lower(make)=lower(?) AND lower(model)=lower(?)
                     AND evidence_type='recall' AND source_title=? LIMIT 1""",
                (make, model, source_title),
            ).fetchone()
            if exists:
                skipped += 1
                continue

            if apply:
                conn.execute(
                    """INSERT INTO vehicle_issues
                       (make, model, year_from, year_to, engine, transmission, market,
                        component, symptoms, known_issue, likely_causes, checks,
                        evidence_type, source_title, source_url, source_date,
                        confidence, status)
                       VALUES (?, ?, ?, ?, '', '', 'Germany', ?, ?, ?, '', ?,
                               'recall', ?, ?, ?, 'official', 'active')""",
                    (
                        make, model, year_from, year_to,
                        defect or "Неисправность по отзывной кампании",
                        description or defect,
                        defect or description,
                        measure or "Проверить применимость кампании по VIN у производителя.",
                        source_title, KBA_CSV_URL, source_date,
                    ),
                )
            added += 1

        if not apply:
            conn.rollback()
    return added, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description="Загрузка официальных автомобильных кампаний")
    parser.add_argument("--db", default="autodoctor.db")
    parser.add_argument("--apply", action="store_true", help="Сохранить записи в базу")
    args = parser.parse_args()

    try:
        rows = fetch_rows()
        added, skipped = import_rows(args.db, rows, args.apply)
    except (requests.RequestException, ValueError, sqlite3.Error, RuntimeError) as exc:
        print(f"Не удалось выполнить загрузку: {exc}")
        raise SystemExit(1)

    if args.apply:
        print(f"Добавлено записей: {added}; пропущено или уже есть: {skipped}")
    else:
        print(f"Найдено записей для импорта: {added}; пропущено: {skipped}")
        print("База не изменена. Для сохранения используйте --apply.")


if __name__ == "__main__":
    main()
