import sqlite3
import unittest
import numpy as np
import acoustics
import advanced
import extras
from media_tools import measure
from sound_diagnostics import patterns,triage,checked_profile,contexts

T=np.arange(64000)/16000

def tone(hz):
    return measure(.25*np.sin(2*np.pi*hz*T)).features

class SoundQuality(unittest.TestCase):
    def test_tonal_patterns_context(self):
        high=tone(1800);low=tone(160)
        self.assertIn("whistle",patterns(high))
        self.assertIn("hum",patterns(low))
        self.assertIn("ремень",triage(high,"свист при запуске"))
        self.assertIn("Тормозная система",triage(high,"писк при торможении"))
        self.assertNotIn("ремень",triage(high,"писк при торможении"))
        self.assertIn("ступичные",triage(low,"гул от колеса с ростом скорости"))
        self.assertNotIn("ступичные",triage(low,""))
    def test_impact_pattern(self):
        rng=np.random.default_rng(42)
        x=.025*np.sin(2*np.pi*137*T)
        for t in range(1600,len(x)-240,3200):
            x[t:t+240]+=.38*rng.normal(0,.35,240)*np.exp(-np.arange(240)/140)
        f=measure(x).features
        self.assertIn("repeated_impacts",patterns(f))
        self.assertIn("ШРУС",triage(f,"щелчок при повороте"))
        self.assertIn("Подвеска",triage(f,"стучит на кочках"))
    def test_broad_noise_not_fault(self):
        f=measure(np.random.default_rng(7).normal(0,.08,len(T))).features
        self.assertIn("broadband",patterns(f))
        self.assertIn("ветер",triage(f))
        self.assertNotIn("колодки",triage(f,""))
        self.assertIn("не продолжай поездку",triage(f,"скрежет при торможении"))
    def test_validation_and_legacy(self):
        f=tone(900)
        self.assertEqual(acoustics.unpack(acoustics.pack(f))["profile"],checked_profile(f["profile"]))
        old=dict(f);old.pop("profile")
        self.assertIsNotNone(acoustics.safe_features(old))
        self.assertEqual(patterns(old),("unclear",))
        f["profile"]["tone_hz"]=float("nan")
        self.assertNotIn("profile",acoustics.safe_features(f))
        self.assertIn("не выделен",triage(old))
    def test_variable_tone_and_limit(self):
        x=.25*np.sin(2*np.pi*(380*T+180*T*T))
        self.assertIn("variable",patterns(measure(x).features))
        self.assertFalse(measure(np.zeros(64000)).startswith("Измерено"))
        self.assertFalse(measure(np.ones(64000)).startswith("Измерено"))
    def test_context_negation(self):
        self.assertNotIn("brakes",contexts("гул не при торможении"))
        self.assertNotIn("brakes",contexts("тормоза не шумят"))
        self.assertNotIn("engine",contexts("не от двигателя"))
        self.assertNotIn("ремень",triage(tone(1500),"свист не при запуске"))
    def test_private_repair_history(self):
        with sqlite3.connect(":memory:") as c:
            c.executescript("""
            CREATE TABLE cars(id INTEGER PRIMARY KEY,user_id INTEGER);
            CREATE TABLE diagnostics(id INTEGER PRIMARY KEY,user_id INTEGER,car_id INTEGER,created_at TEXT,symptoms TEXT);
            CREATE TABLE repair_feedback(diagnosis_id INTEGER,uid INTEGER,outcome TEXT,note TEXT);
            INSERT INTO cars VALUES(1,5),(2,6);
            INSERT INTO diagnostics VALUES(1,5,1,'2026-12-19','свист при запуске'),(2,6,2,'2026-12-19','свист при запуске');
            INSERT INTO repair_feedback VALUES(1,5,'fixed','private note'),(2,6,'fixed','secret');
            """)
            acoustics.init(c)
            f=tone(1800)
            acoustics.save(c,1,f);acoustics.save(c,2,f)
            hit=acoustics.personal_repair_match(c,5,1,f,"пищит при запуске")
            self.assertIn("№1",hit)
            self.assertNotIn("private note",hit)
            self.assertFalse(acoustics.personal_repair_match(c,5,2,f,"свист при запуске"))
            self.assertFalse(acoustics.personal_repair_match(c,5,1,f,"свист при торможении"))
            self.assertFalse(acoustics.personal_repair_match(c,5,1,tone(300),"свист при запуске"))
            c.execute("UPDATE repair_feedback SET outcome='unfixed' WHERE diagnosis_id=1")
            self.assertFalse(acoustics.personal_repair_match(c,5,1,f,"свист при запуске"))
    def test_vin_prefill(self):
        fields=[("Марка / Make","Toyota"),("Модель / Model","Camry"),("Год / Year","2015")]
        self.assertEqual(advanced.vin_garage_fields(fields,True),dict(name="Toyota Camry",make="Toyota",model="Camry",year="2015"))
        self.assertIsNone(advanced.vin_garage_fields(fields,False))
        self.assertIsNone(advanced.vin_garage_fields(fields[:-1],True))
    def test_budget(self):
        cur,parts,labor,pct=extras.parse_estimate_budget("RUB 10000-14000 5000-7000 10%")
        self.assertEqual(extras.budget_with_reserve((parts[0]+labor[0],parts[1]+labor[1]),pct),(1650000,2310000))
        self.assertRaises(ValueError,extras.parse_estimate_budget,"RUB 100 200 101%")

if __name__=="__main__":
    unittest.main()
