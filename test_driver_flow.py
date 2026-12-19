"""Driver-first regression tests: synthetic cars and messages, no live bot/API."""
import os
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
import main as m
import diagnostic_flow as d
from vehicle_knowledge import find_vehicle_issues


class DriverFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        ctx=patch.object(m,"DB_PATH",Path(tmp.name)/"garage.db");ctx.start();self.addCleanup(ctx.stop)
        ctx=patch.dict(os.environ,{"BOT_TOKEN":"","GROQ_API_KEY":"","PLUS_STARS":"99"});ctx.start();self.addCleanup(ctx.stop)
        m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,created_at) VALUES(1,1,'My Toyota','Toyota','Yaris','2018','test')")
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,created_at) VALUES(2,2,'Other car','ВАЗ','2114','2009','test')")
            m._save_selected(c,1,1)
        self.msg=SimpleNamespace(from_user=SimpleNamespace(id=1),chat=SimpleNamespace(id=1,type="private"),answer=AsyncMock(),text="",caption=None)
        self.bot=AsyncMock();self.state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))

    async def start(self,text):
        await m.diagnosis_start(self.msg,self.state)
        self.msg.text=text
        await m.diagnosis_symptoms(self.msg,self.state)

    def test_exact_vaz_identity(self):
        for value in ("ВАЗ 2114","ВАЗ-2114","Lada 2114","Лада Самара 2114","вАЗ 2114"):
            self.assertEqual(d.parse_vehicle(value), ("ВАЗ","2114",""))
        self.assertNotEqual(d.identity("ВАЗ","2114"),d.identity("LADA","2115"))
        self.assertNotEqual(d.identity("ВАЗ","2114"),d.identity("LADA","21140"))
        self.assertNotEqual(d.identity("ВАЗ","2114"),d.identity("LADA","Samara"))
        self.assertEqual(d.parse_vehicle("Toyota Camry не заводится"),("Toyota","Camry","не заводится"))
        self.assertIsNone(d.parse_vehicle("2114"));self.assertEqual(d.parse_vehicle("2114",True),("ВАЗ","2114",""))
        self.assertIsNone(d.parse_vehicle("Не заводится"))

    async def test_vaz_does_not_replace_with_selected_car(self):
        await self.start("ВАЗ 2114, не заводится")
        self.assertEqual(await self.state.get_state(),m.Diagnosis.confirm.state)
        self.assertEqual((await self.state.get_data())["pending_vehicle"],{"make":"ВАЗ","model":"2114"})
        self.assertIn("Что делать сейчас",self.msg.answer.await_args.args[0]);self.assertIn("2114",self.msg.answer.await_args.args[0]);self.assertNotIn("Yaris",self.msg.answer.await_args.args[0])
        self.assertEqual(len(m.cars_for(1)),1)
        self.msg.text=m.DIAG_ONCE;await m.diagnosis_once(self.msg,self.state)
        self.assertEqual(await self.state.get_state(),m.Diagnosis.media.state)
        self.assertEqual((await self.state.get_data())["temporary_car"],{"make":"ВАЗ","model":"2114"})
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"analyze_with_groq",new_callable=AsyncMock) as model:
            model.return_value="Возможна проблема запуска, нужна проверка."
            self.msg.text=m.DIAG_FINISH;await m.diagnosis_skip(self.msg,self.state,self.bot)
            self.assertEqual(model.await_args.args[1]["model"],"2114")
            self.assertEqual(model.await_args.args[1]["make"],"ВАЗ")
        self.assertEqual(m.used(1,"text",datetime.now(timezone.utc).date().isoformat()),1)
        self.assertEqual(m.selected_car(1)["id"],1)
        with m.db() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM diagnostics").fetchone()[0],0)
        self.assertIn("не сохранён",self.msg.answer.await_args.args[0])

    async def test_known_exact_other_car_and_one_question(self):
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,created_at) VALUES(3,1,'Samara','LADA','ВАЗ-2114','2010','test')")
            c.execute("INSERT INTO cars(id,user_id,name,make,model,created_at) VALUES(4,1,'Other Lada','ВАЗ','2115','test')")
        await self.start("ВАЗ-2114, скрип при торможении")
        self.assertEqual((await self.state.get_data())["car_id"],3)
        text=self.msg.answer.await_args.args[0];self.assertIn("Что делать сейчас",text);self.assertEqual(text.count("Один вопрос"),1);self.assertNotIn("2115",text)
        self.assertEqual(m.used(1,"text",datetime.now(timezone.utc).date().isoformat()),0)

    async def test_no_car_quick_confirmation_and_save(self):
        self.msg.from_user.id=5;self.msg.chat.id=5
        await m.diagnosis_start(self.msg,self.state);self.assertEqual(await self.state.get_state(),m.Diagnosis.vehicle.state)
        self.msg.text="ВАЗ 2114, стук двигателя";await m.diagnosis_vehicle_text(self.msg,self.state)
        self.assertEqual(len(m.cars_for(5)),0)
        self.msg.text=m.DIAG_CONFIRM;await m.diagnosis_confirm_vehicle(self.msg,self.state)
        self.assertEqual(len(m.cars_for(5)),1);car=m.selected_car(5);self.assertEqual((car["make"],car["model"],car["year"],car["engine"]),("ВАЗ","2114","",""))
        with patch.object(m,"extract_media",return_value=None):
            self.msg.text=m.DIAG_FINISH;await m.diagnosis_skip(self.msg,self.state,self.bot)
        with m.db() as c:
            row=c.execute("SELECT car_id,analysis FROM diagnostics WHERE user_id=5").fetchone()
            self.assertEqual(row["car_id"],car["id"]);self.assertIn("ВАЗ 2114",row["analysis"]);self.assertIn("Что делать сейчас",row["analysis"])

    async def test_critical_before_selection_or_quota(self):
        self.msg.from_user.id=5;self.msg.chat.id=5
        await m.diagnosis_start(self.msg,self.state)
        self.msg.text="Педаль тормоза провалилась";await m.diagnosis_vehicle_text(self.msg,self.state)
        self.assertIn("не продолжай движение",self.msg.answer.await_args.args[0])
        self.assertEqual(len(m.cars_for(5)),0)
        self.assertEqual(await self.state.get_state(),m.Diagnosis.vehicle.state)
        self.assertTrue(m.critical_warnings("горит масленка"));self.assertTrue(m.critical_warnings("дыма нет, пахнет бензином"));self.assertFalse(m.critical_warnings("дыма нет, слышу свист"))

    async def test_critical_full_result_never_needs_external_model(self):
        await self.start("Горит масленка")
        self.assertIn("не продолжай движение",self.msg.answer.await_args.args[0])
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"analyze_with_groq",new_callable=AsyncMock) as model:
            self.msg.text=m.DIAG_FINISH;await m.diagnosis_skip(self.msg,self.state,self.bot);model.assert_not_awaited()

    async def test_caption_other_car_not_charged_or_downloaded(self):
        await m.diagnosis_start(self.msg,self.state)
        self.msg.caption="ВАЗ 2114, свист при запуске"
        with patch.object(m,"extract_media",return_value=("file","voice",".ogg",3)):
            await m.save_diagnosis(self.msg,self.state,self.bot)
        self.bot.download.assert_not_awaited();self.assertEqual(await self.state.get_state(),m.Diagnosis.confirm.state)
        self.assertEqual(m.used(1,"sound",datetime.now(timezone.utc).date().isoformat()),0)

    def test_knowledge_only_exact_and_known_year(self):
        with m.db() as c:
            for make,model,year,marker in (("LADA","2114",2008,"CORRECT"),("LADA","2115",2008,"WRONG_NEIGHBOR"),("ВАЗ","21140",2008,"WRONG_PREFIX"),("LADA","2114",2015,"WRONG_YEAR")):
                c.execute("""INSERT INTO vehicle_issues(make,model,year_from,year_to,component,symptoms,known_issue,evidence_type,source_title,source_url)
                           VALUES(?,?,?,?,?,?,?,?,?,?)""",(make,model,year,year,"тормоз","тормоза",marker,"manufacturer","Synthetic fixture","https://example.invalid"))
        car={"make":"ВАЗ","model":"2114","year":"2008","engine":""}
        output=find_vehicle_issues(m.DB_PATH,car,"тормоза")
        self.assertEqual([x["known_issue"] for x in output],["CORRECT"])
        self.assertEqual(find_vehicle_issues(m.DB_PATH,dict(car,year=""),"тормоза"),[])


if __name__=="__main__":unittest.main()
