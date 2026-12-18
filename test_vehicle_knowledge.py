import sqlite3
import tempfile
import unittest
from pathlib import Path

from vehicle_knowledge import find_vehicle_issues, init_vehicle_knowledge


class VehicleSearchTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.db"
        self.car = dict(make="лада", model="веста", year="2020", engine="1.6")
        with sqlite3.connect(self.path) as conn:
            init_vehicle_knowledge(conn)

    def add(self, component, make="лада", model="веста", year=2020, engine="", count=1):
        with sqlite3.connect(self.path) as conn:
            conn.executemany(
                """INSERT INTO vehicle_issues
                   (make, model, year_from, engine, component, symptoms, known_issue,
                    evidence_type, source_title, source_url, updated_at)
                   VALUES (?, ?, ?, ?, ?, '', '', 'recall', 'test', '', ?)""",
                [(make, model, year, engine, component, "2025" if count > 1 else "2024")] * count,
            )

    def test_older_match_after_hundred_unrelated_recalls(self):
        self.add("стекло", count=100)
        self.add("тормоза")
        results = find_vehicle_issues(self.path, self.car, "тормоза")
        self.assertEqual([r["component"] for r in results], ["тормоза"])

    def test_cyrillic_case_and_vehicle_filters(self):
        self.add("тормоза", make="ЛАДА", model="Веста")
        self.add("тормоза", model="Гранта")
        self.add("тормоза", year=2021)
        self.add("тормоза", engine="2.0")
        results = find_vehicle_issues(self.path, self.car, "тормоза")
        self.assertEqual([r["model"] for r in results], ["Веста"])
