"""Exact vehicle matching, curated reference scope, no real provider calls."""
import os,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
from types import SimpleNamespace
import diagnostic_flow as d
import vehicle_catalog as catalog
from vehicle_knowledge import init_vehicle_knowledge,find_vehicle_issues
from vehicle_reference import MANUAL_ROWS

class CatalogTests(unittest.TestCase):
    def test_catalog_has_all_regions_and_no_duplicate_canonical_models(self):
        brands,models,aliases=catalog.catalog_stats()
        self.assertGreaterEqual(brands,45);self.assertGreaterEqual(models,400)
        for brand in ("ВАЗ","Toyota","Hyundai","Renault","Haval","Geely","Chery"):self.assertIn(brand,catalog.MODELS)
        for brand,names in catalog.MODELS.items():
            self.assertEqual(len(names),len(set(d.identity(brand,name) for name in names)))
    def test_russian_aliases_and_year(self):
        cases=[
            ("Тойота Камри 2018, троит",("Toyota","Camry","2018","троит")),
            ("ВАЗ 2114 2009, не заводится",("ВАЗ","2114","2009","не заводится")),
            ("2114 2009, не заводится",("ВАЗ","2114","2009","не заводится")),
            ("Солярис 2017, не заводится",("Hyundai","Solaris","2017","не заводится")),
            ("Хавейл Джолион 2024, горит чек",("Haval","Jolion","2024","горит чек")),
            ("Чери Тигго 7 Про Макс",("Chery","Tiggo 7 Pro Max","","")),
            ("Ford Фокус 2 2009, гул",("Ford","Focus II","2009","гул")),
            ("Peugeot 2008",("Peugeot","2008","","")),
            ("Peugeot 2008 2019, стук",("Peugeot","2008","2019","стук")),
        ]
        for raw,expected in cases:
            self.assertEqual(d.vehicle_details(*d.parse_vehicle(raw,True)),expected)
    def test_ambiguity_and_unknown_model(self):
        for raw in ("Нива, стук","Логан, не заводится","Toyota Camry или Kia Rio, стук","ВАЗ 2114 или ВАЗ 2115"):
            self.assertTrue(d.ambiguous_vehicle(raw));self.assertIsNone(d.parse_vehicle(raw,True))
        self.assertEqual(d.parse_vehicle("LADA 21140"),("ВАЗ","21140",""))
        self.assertNotEqual(d.identity("Chery","Tiggo 7 Pro Max"),d.identity("Chery","Tiggo 7"))
        self.assertNotEqual(d.identity("Ford","Focus 2"),d.identity("Ford","Focus 3"))
        self.assertNotEqual(d.identity("Toyota","Camry XV40"),d.identity("Toyota","Camry"))
        self.assertNotEqual(d.identity("Kia","Rio X"),d.identity("Kia","Rio"))
        self.assertNotEqual(d.identity("ВАЗ","Niva"),d.identity("Chevrolet","Niva"))
        self.assertNotEqual(d.identity("Geely","Coolray"),d.identity("Belgee","X50"))
        self.assertEqual(d.parse_vehicle("Редкая марка | Test 123",True),("Редкая марка","Test 123",""))
    def test_curated_coverage_and_no_neighbors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"knowledge.sqlite"
            with sqlite3.connect(p) as c:
                init_vehicle_knowledge(c);init_vehicle_knowledge(c)
                self.assertEqual(c.execute("select count(*) from vehicle_issues where evidence_type='manual'").fetchone()[0],8+len(MANUAL_ROWS))
                self.assertEqual(c.execute("select count(distinct source_url) from vehicle_issues where evidence_type='manual'").fetchone()[0],24)
            def lookup(make,model,year,symptoms):
                return find_vehicle_issues(p,dict(make=make,model=model,year=year,engine=""),symptoms)
            self.assertTrue(lookup("Джили","Кулрей","2022","не заводится"))
            self.assertFalse(lookup("Geely","Coolray","2024","не заводится"))
            self.assertFalse(lookup("Geely","Coolray","","не заводится"))
            self.assertTrue(lookup("Lada","Гранта","2023","горит абс"))
            self.assertFalse(lookup("Lada","Granta Cross","2023","горит абс"))
            self.assertTrue(lookup("Chery","Tiggo 4 New","2024","горит масленка"))
            self.assertFalse(lookup("Chery","Tiggo 4 Pro","2024","горит масленка"))
            self.assertFalse(lookup("Toyota","Camry","2007–2008","горит масленка"))
            self.assertFalse(lookup("Kia","Rio","2017","стук двигателя"))
            self.assertFalse(lookup("Haval","F7x","2024","не распознается смарт ключ"))
            self.assertTrue(lookup("Haval","Джолион","2024","не распознается смарт ключ"))
    def test_unknown_engine_and_transmission_restrictions(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"knowledge.sqlite"
            with sqlite3.connect(p) as c:
                init_vehicle_knowledge(c)
                c.execute("""INSERT INTO vehicle_issues(make,model,year_from,year_to,engine,transmission,component,symptoms,known_issue,evidence_type,source_title,source_url)
                   VALUES('Toyota','Camry',2019,2019,'2AR-FE','AT','двигатель','стук','fixture','manufacturer','Synthetic','https://example.invalid')""")
            car=dict(make="Toyota",model="Камри",year="2019",engine="2AR-FE")
            self.assertFalse(find_vehicle_issues(p,car,"стук"))
            self.assertFalse(find_vehicle_issues(p,dict(car,transmission="MT"),"стук"))
            self.assertTrue(find_vehicle_issues(p,dict(car,transmission="AT"),"стук"))

class YearFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import main as m
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        self.m=m
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        for k,v in [("DB_PATH",Path(tmp.name)/"test.sqlite"),("MEDIA_DIR",Path(tmp.name)/"media")]:
            p=patch.object(m,k,v);p.start();self.addCleanup(p.stop)
        m.MEDIA_DIR.mkdir();m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,created_at) VALUES(1,1,'Old Camry','Toyota','Camry','2007','test')")
            m._save_selected(c,1,1)
        self.state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        self.msg=SimpleNamespace(from_user=SimpleNamespace(id=1),chat=SimpleNamespace(id=1,type="private"),answer=AsyncMock(),text="",caption=None)
    async def test_year_mismatch_never_attaches_to_existing_car(self):
        m=self.m;await m.diagnosis_start(self.msg,self.state)
        self.msg.text="Тойота Камри 2018, не заводится";await m.diagnosis_symptoms(self.msg,self.state)
        data=await self.state.get_data();self.assertEqual(data["pending_vehicle"],dict(make="Toyota",model="Camry",year="2018"))
        self.assertEqual(data["pending_ids"],[])
        self.assertIn("2018",self.msg.answer.await_args.args[0])
        self.msg.text=m.DIAG_ONCE;await m.diagnosis_once(self.msg,self.state)
        self.assertEqual((await self.state.get_data())["temporary_car"]["year"],"2018")
        self.msg.text=m.DIAG_FINISH
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"analyze_with_groq",new_callable=AsyncMock,return_value=None) as model:
            await m.diagnosis_skip(self.msg,self.state,AsyncMock())
            self.assertEqual(model.await_args.args[1]["year"],"2018")
        self.assertEqual(m.selected_car(1)["year"],"2007")
    async def test_identical_year_reuses_alias(self):
        m=self.m;await m.diagnosis_start(self.msg,self.state)
        self.msg.text="Камри 2007, скрип при торможении";await m.diagnosis_symptoms(self.msg,self.state)
        self.assertEqual((await self.state.get_data())["car_id"],1)
    async def test_year_only_vehicle_selection_retains_symptom(self):
        m=self.m;await m.diagnosis_vehicle_prompt(self.msg,self.state,"Не заводится")
        self.msg.text="ВАЗ 2114 2009";await m.diagnosis_vehicle_text(self.msg,self.state)
        data=await self.state.get_data()
        self.assertEqual(data["symptoms"],"Не заводится")
        self.assertEqual(data["pending_vehicle"]["year"],"2009")
    async def test_caption_different_year_not_downloaded(self):
        m=self.m;await m.diagnosis_start(self.msg,self.state)
        self.msg.caption="Toyota Camry 2018, свист"
        bot=AsyncMock()
        with patch.object(m,"extract_media",return_value=("id","voice",".ogg",4)):
            await m.save_diagnosis(self.msg,self.state,bot)
        bot.download.assert_not_awaited()
        self.assertEqual((await self.state.get_data())["pending_vehicle"]["year"],"2018")

if __name__=="__main__":unittest.main()
