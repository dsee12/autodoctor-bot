"""Импорт официальных отзывных кампаний NHTSA в vehicle_issues.

По умолчанию работает в режиме предварительного просмотра. Для записи в БД
нужно явно передать --apply. Жалобы владельцев не импортируются как дефекты.
"""
from __future__ import annotations

import argparse
import sqlite3
from urllib.parse import urlencode

import requests
from requests.exceptions import HTTPError, RequestException

API_URL = "https://api.nhtsa.gov/recalls/recallsByVehicle"
TIMEOUT = (5, 30)


def fetch_recalls(make: str, model: str, year: int) -> tuple[list[dict], str]:
    params = {"make": make, "model": model, "modelYear": year}
    response = requests.get(API_URL, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("results", []), list):
        raise ValueError("Неожиданный формат ответа NHTSA")
    return payload.get("results", []), f"{API_URL}?{urlencode(params)}"


def import_recalls(db_path: str, make: str, model: str, year: int, apply: bool) -> tuple[int, int]:
    records, query_url = fetch_recalls(make, model, year)
    added = 0
    skipped = 0

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        required = {row["name"] for row in conn.execute("PRAGMA table_info(vehicle_issues)")}
        if not {"make", "model", "year_from", "year_to", "market", "component",
                "symptoms", "known_issue", "likely_causes", "checks", "evidence_type",
                "source_title", "source_url", "source_date", "confidence", "status"} <= required:
            raise RuntimeError("Структура vehicle_issues не соответствует ожидаемой")

        for item in records:
            campaign = str(item.get("NHTSACampaignNumber") or "").strip()
            component = str(item.get("Component") or "").strip()
            summary = str(item.get("Summary") or "").strip()
            consequence = str(item.get("Consequence") or "").strip()
            remedy = str(item.get("Remedy") or "").strip()
            if not campaign or not component or not summary:
                skipped += 1
                continue

            title = f"NHTSA recall {campaign}"
            exists = conn.execute(
                """SELECT 1 FROM vehicle_issues
                   WHERE lower(make)=lower(?) AND lower(model)=lower(?)
                     AND year_from=? AND year_to=? AND evidence_type='recall'
                     AND source_title=? LIMIT 1""",
                (make, model, year, year, title),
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
                       VALUES (?, ?, ?, ?, '', '', 'USA', ?, ?, ?, ?, ?,
                               'recall', ?, ?, ?, 'official', 'active')""",
                    (
                        str(item.get("Make") or make).strip(),
                        str(item.get("Model") or model).strip(),
                        year, year, component,
                        consequence or summary,
                        summary,
                        "В официальной записи указана отзывная кампания; применимость к конкретному автомобилю проверяется по VIN.",
                        remedy or "Проверить статус кампании у производителя или официального дилера по VIN.",
                        title, query_url, str(item.get("ReportReceivedDate") or ""),
                    ),
                )
            added += 1

        if not apply:
            conn.rollback()

    return added, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description="Импорт официальных отзывов NHTSA")
    parser.add_argument("--make", required=True, help="Марка, как в каталоге NHTSA")
    parser.add_argument("--model", required=True, help="Модель, как в каталоге NHTSA")
    parser.add_argument("--year", required=True, type=int, help="Модельный год")
    parser.add_argument("--db", default="autodoctor.db", help="Путь к SQLite базе")
    parser.add_argument("--apply", action="store_true", help="Записать найденные кампании в БД")
    args = parser.parse_args()

    if not 1900 <= args.year <= 2100:
        parser.error("Год должен быть в диапазоне 1900–2100")

    try:
        added, skipped = import_recalls(args.db, args.make, args.model, args.year, args.apply)
    except HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "неизвестен"
        detail = ""
        if exc.response is not None:
            try:
                payload = exc.response.json()
                detail = str(payload.get("message") or payload.get("Message") or "")
            except ValueError:
                detail = exc.response.text[:300]
        if status == 400:
            print(
                f"NHTSA не принимает марку/модель/год: {args.make} {args.model} {args.year}. "
                "Возможно, этой модели нет в американском каталоге. "
                "Это не означает, что у автомобиля нет отзывных кампаний."
            )
        else:
            print(f"Источник NHTSA временно вернул HTTP {status}. Повторите проверку позже.")
        if detail:
            print(f"Ответ источника: {detail}")
        raise SystemExit(0)
    except (RequestException, ValueError) as exc:
        print(f"Не удалось получить корректный ответ NHTSA: {exc}")
        raise SystemExit(1)

    mode = "записано" if args.apply else "найдено для предварительного просмотра"
    print(f"NHTSA: {mode}: {added}; пропущено/дубликатов: {skipped}")
    if not args.apply:
        print("Ничего не изменено. Для записи повторите команду с флагом --apply.")


if __name__ == "__main__":
    main()
