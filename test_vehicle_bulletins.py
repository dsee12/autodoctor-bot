"""Regression tests: strict scope, explicit configuration, idempotent seed."""
import sqlite3,tempfile,unittest
from pathlib import Path
from vehicle_bulletins import RECORDS
from vehicle_catalog import MODELS
from vehicle_knowledge import init_vehicle_knowledge,find_vehicle_issues,format_vehicle_issues
class BulletinsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.p=Path(tmp.name)/"test.sqlite"
        with sqlite3.connect(self.p) as c:
            init_vehicle_knowledge(c);init_vehicle_knowledge(c)
    def lookup(self,make,model,year,symptoms,engine="",transmission="",market=""):
        rows=find_vehicle_issues(self.p,dict(make=make,model=model,year=year,engine=engine,transmission=transmission,market=market),symptoms)
        return [r for r in rows if r["confidence"]=="conditional"]
    def test_seed(self):
        with sqlite3.connect(self.p) as c:
            self.assertEqual(c.execute("select count(*) from vehicle_issues where confidence='conditional'").fetchone()[0],len(RECORDS))
            self.assertEqual(c.execute("select count(*) from vehicle_issues").fetchone()[0],52+len(RECORDS))
        self.assertGreaterEqual(len(RECORDS),70)
        for r in RECORDS:
            self.assertIn(r.model,MODELS[r.make])
            self.assertTrue(r.engine or r.transmission)
            self.assertTrue(r.source_url.startswith("https://"))
            self.assertTrue(r.patterns)
    def test_vaz_exact_engine(self):
        a=self.lookup("Лада","2114","2009","троит; двигатель: 11183")
        self.assertEqual([x["engine"] for x in a],["11183"])
        self.assertIn("катушку",a[0]["known_issue"])
        self.assertFalse(self.lookup("ВАЗ","2114","2009","троит",engine="1.6 бензин"))
        self.assertFalse(self.lookup("ВАЗ","2115","2009","троит",engine="11183"))
        self.assertFalse(self.lookup("ВАЗ","2114","2009","троит; двигатель: 11183",engine="2111"))
    def test_toyota_scoped_engine(self):
        s="краткий стук после холодного запуска"
        self.assertTrue(self.lookup("Тойота","Камри","2011",s,"2AR-FE"))
        self.assertFalse(self.lookup("Toyota","Camry","2011","стук двигателя","2AR-FE"))
        for year,engine in [("2013","2AR-FE"),("2011","2GR-FE"),("","2AR-FE"),("2011","2.5")]:
            self.assertFalse(self.lookup("Toyota","Camry",year,s,engine))
        self.assertFalse(self.lookup("Toyota","Camry","2011",s,"2AR-FE",market="Россия"))
        self.assertTrue(self.lookup("Toyota","Camry","2011",s+"; двигатель: 2AR-FE; рынок: США"))
    def test_transmission(self):
        s="вибрация при плавном разгоне"
        self.assertTrue(self.lookup("Ford","Фокус","2014",s+"; коробка: DPS6"))
        self.assertTrue(self.lookup("Ford","Focus","2014",s,transmission="DPS6"))
        self.assertFalse(self.lookup("Ford","Focus","2014",s,transmission="AT"))
        self.assertFalse(self.lookup("Ford","Focus","2014",s+"; коробка: DPS6",transmission="MT"))
        self.assertFalse(self.lookup("Ford","Focus","2014",s+"; коробка: не DPS6"))
        self.assertFalse(self.lookup("Ford","Focus","2014",s+"; коробка: DPS6 или MT"))
    def test_nissan_code_and_symptom(self):
        s="рывки и P17F0"
        self.assertTrue(self.lookup("Nissan","Rogue","2015",s,transmission="CVT"))
        self.assertFalse(self.lookup("Nissan","Rogue","2015","P17F0",transmission="CVT"))
        self.assertFalse(self.lookup("Nissan","Rogue","2015","рывки, нет P17F0",transmission="CVT"))
        self.assertFalse(self.lookup("Nissan","Rogue Sport","2015",s,transmission="CVT"))
        self.assertFalse(self.lookup("Nissan","Altima","2014",s,transmission="CVT"))
        self.assertTrue(self.lookup("Nissan","Altima","2014",s,"QR25DE","CVT"))
    def test_hyundai_two_fields(self):
        s="дрожь на малой скорости; коробка: 7DCT"
        self.assertTrue(self.lookup("Hyundai","Tucson","2017",s,"1.6 turbo"))
        self.assertFalse(self.lookup("Hyundai","Tucson","2017",s,"1.6"))
        self.assertFalse(self.lookup("Hyundai","Tucson","2017","дрожь на малой скорости","1.6T"))
    def test_code_and_engine(self):
        self.assertTrue(self.lookup("Volkswagen","Тигуан","2012","треск после запуска P0016","CCTA"))
        self.assertFalse(self.lookup("Volkswagen","Tiguan","2012","P0016","CCTA"))
        self.assertFalse(self.lookup("Volkswagen","Tiguan","2012","треск P0016","CAWA"))
        self.assertTrue(self.lookup("Kia","Sportage","2019","P1326","2.4 GDI"))
        self.assertFalse(self.lookup("Kia","Sportage","2019","P1326","2.4 MPI"))
    def test_model_and_transmission_scope(self):
        self.assertTrue(self.lookup("Subaru","Forester","2015","расход масла","FB25","MT"))
        self.assertFalse(self.lookup("Subaru","Forester","2015","расход масла","FB25","CVT"))
        self.assertTrue(self.lookup("Mitsubishi","Outlander","2018","P0776",transmission="W1CJC"))
        self.assertFalse(self.lookup("Mitsubishi","Outlander","2018","P0776",transmission="CVT"))
    def test_ai_scope_explicit(self):
        report=format_vehicle_issues(self.lookup("Toyota","Camry","2012","вибрация при плавном разгоне",transmission="U760E"))
        for value in ("U760E","США","VIN","conditional"):self.assertIn(value,report)
        self.assertNotIn("https://",report)

if __name__=="__main__":unittest.main()
