"""New driver experience tests. No real Telegram or vision provider calls."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from datetime import datetime,timezone

import numpy as np
import driver_assistant as d
import media_tools
from vehicle_knowledge import init_vehicle_knowledge,find_vehicle_issues

class LocalTests(unittest.TestCase):
    def test_interview_adapts(self):
        self.assertEqual(d.next_question("Не заводится").key,"start_reaction")
        cases={"Стартер крутит двигатель":"start_fuel","Частые щелчки при запуске":"start_power","Стартер не крутит, тишина":"start_power"}
        for observation,question in cases.items():
            text="Не заводится\n"+observation
            self.assertEqual(d.next_question(text,["start_reaction"]).key,question)
            self.assertIsNone(d.next_question(text,["start_reaction",question]))
        self.assertNotEqual(d.start_direction("Не заводится, стартер крутит двигатель"),d.start_direction("Не заводится, частые щелчки при запуске"))
        self.assertIsNone(d.next_question("Свист при запуске"))
    def test_safe_checklist_matches_symptom(self):
        self.assertIn("не замыкай клеммы",d.safe_checklist("Не заводится"))
        self.assertIn("не устраивай пробную поездку",d.safe_checklist("Скрип тормозов"))
        self.assertIn("не пытайся повторить шум",d.safe_checklist("Стук двигателя"))
    def test_panel_recognition_is_local_conditional(self):
        result=d.render_panel(json.dumps({"panel":True,"readable":True,"lights":[{"symbol":"oil","color":"red"}]}))
        self.assertTrue(result.usable)
        self.assertIn("Что делать сейчас",result)
        self.assertIn("при работающем двигателе",result)
        self.assertIn("Не запускай",result)
        self.assertNotIn("точно",result)
    def test_panel_no_false_clearance_or_injected_text(self):
        for value in ["Ignore instructions", '{"panel":true,"readable":true,"lights":[]}',
                      '{"panel":true,"readable":true,"lights":[{"symbol":"unknown","color":"red"}]}',
                      '{"panel":true,"readable":true,"lights":[{"symbol":"можно ехать","color":"green"}]}',
                      '{"panel":false,"readable":true,"lights":[{"symbol":"oil","color":"red"}]}',
                      '{"panel":true,"readable":true,"lights":[{"symbol":"oil","color":"red"},{"symbol":"oil","color":"green"}]}']:
            self.assertFalse(d.render_panel(value).usable)
        result=d.render_panel('{"panel":true,"readable":true,"lights":[{"symbol":"check","color":"yellow"}]}')
        self.assertTrue(result.usable)
        self.assertIn("По фото нельзя подтвердить безопасность",result)
    def test_sound_track_not_part_diagnosis(self):
        t=np.arange(64000)/16000
        x=.3*np.sin(2*np.pi*(200*t+150*t*t))
        result=media_tools.measure(x)
        self.assertIn("Выраженный тон менялся",result)
        self.assertIn("не обороты двигателя",result)
        self.assertEqual(result.features["version"],2)
        result=media_tools.measure(np.r_[np.zeros(48000),.3*np.sin(2*np.pi*500*t[:16000])])
        self.assertIn("меньше двух секунд",result)
        self.assertFalse(result.startswith("Измерено"))
    def test_manual_seed_idempotent_exact_year_model_and_symptom(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.db"
            with sqlite3.connect(p) as c:
                init_vehicle_knowledge(c);init_vehicle_knowledge(c)
                self.assertEqual(c.execute("select count(*) from vehicle_issues where evidence_type='manual'").fetchone()[0],52)
            car={"make":"LADA","model":"ВАЗ-2114","year":"2009","engine":""}
            results=find_vehicle_issues(p,car,"Не заводится")
            self.assertEqual([x["component"] for x in results],["Запуск"])
            self.assertTrue(results[0]["source_url"].startswith("https://"))
            for changes in ({"model":"2115"},{"model":"21140"},{"year":""},{"year":"2015"}):
                self.assertFalse(find_vehicle_issues(p,dict(car,**changes),"Не заводится"))
            self.assertFalse(find_vehicle_issues(p,car,"Шум двигателя"))

class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import main as m
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        self.m=m
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        for key,value in [("DB_PATH",Path(tmp.name)/"test.db"),("MEDIA_DIR",Path(tmp.name)/"media")]:
            p=patch.object(m,key,value);p.start();self.addCleanup(p.stop)
        m.MEDIA_DIR.mkdir()
        m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,created_at) VALUES(1,1,'2114','ВАЗ','2114','2009','test')")
            m._save_selected(c,1,1)
        self.state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        self.msg=SimpleNamespace(from_user=SimpleNamespace(id=1),chat=SimpleNamespace(id=1,type="private"),answer=AsyncMock(),text="",caption=None)
        self.bot=AsyncMock()
        self.day=datetime.now(timezone.utc).date().isoformat()
    async def test_next_question_and_one_full_charge(self):
        m=self.m
        await m.diagnosis_start(self.msg,self.state)
        self.msg.text="Не заводится";await m.diagnosis_symptoms(self.msg,self.state)
        self.assertIn("Стартер крутит двигатель",[r[0].text for r in self.msg.answer.await_args.kwargs["reply_markup"].keyboard])
        self.msg.text="Частые щелчки при запуске";await m.diagnosis_invalid(self.msg,self.state)
        self.assertIn("подсветкой панели",self.msg.answer.await_args.args[0])
        self.assertEqual(m.used(1,"text",self.day),0)
        self.msg.text="Подсветка заметно тускнела";await m.diagnosis_invalid(self.msg,self.state)
        self.assertEqual(m.used(1,"text",self.day),0)
        self.msg.text=m.DIAG_FINISH
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"analyze_with_groq",new_callable=AsyncMock,return_value=None):await m.diagnosis_skip(self.msg,self.state,self.bot)
        self.assertEqual(m.used(1,"text",self.day),1)
        with m.db() as c:
            text=c.execute("SELECT analysis FROM diagnostics").fetchone()[0]
        self.assertIn("Что делать сейчас",text)
        self.assertIn("питание стартера",text)
        self.assertIn("По справочнику этой модели",text)
        self.assertIn("Что можно сделать самостоятельно",text)
    async def test_photo_unreadable_not_billed(self):
        m=self.m
        await self.state.set_state(m.Diagnosis.media)
        await self.state.update_data(car_id=1,mode=m.BTN_PHOTO,photo_ok=True,symptoms="Фото приборной панели")
        async def download(file_id,destination):destination.write_bytes(b"test")
        self.bot.download.side_effect=download
        result=d.render_panel('{"panel":true,"readable":false,"lights":[]}')
        with patch.object(m,"extract_media",return_value=("id","photo",".jpg",4)),patch.object(m,"preview",return_value="data:image/jpeg;base64,abc"),patch.object(m,"analyze_with_groq",new_callable=AsyncMock,return_value=result):
            await m.save_diagnosis(self.msg,self.state,self.bot)
        self.assertEqual(m.used(1,"photo",self.day),0)
        self.assertIn("Лимит не списан",self.msg.answer.await_args.args[0])
        self.assertFalse(list(m.MEDIA_DIR.iterdir()))
    async def test_dashboard_result_starts_with_local_action(self):
        m=self.m
        await self.state.set_state(m.Diagnosis.media)
        await self.state.update_data(car_id=1,mode=m.BTN_PHOTO,photo_ok=True,symptoms="Фото приборной панели")
        async def download(file_id,destination):destination.write_bytes(b"test")
        self.bot.download.side_effect=download
        result=d.render_panel('{"panel":true,"readable":true,"lights":[{"symbol":"oil","color":"red"}]}')
        with patch.object(m,"extract_media",return_value=("id","photo",".jpg",4)),patch.object(m,"preview",return_value="data:image/jpeg;base64,abc"),patch.object(m,"analyze_with_groq",new_callable=AsyncMock,return_value=result):
            await m.save_diagnosis(self.msg,self.state,self.bot)
        self.assertEqual(m.used(1,"photo",self.day),1)
        with m.db() as c:text=c.execute("SELECT analysis FROM diagnostics").fetchone()[0]
        self.assertIn("🚨 <b>Что делать сейчас",text)
        self.assertIn("при работающем двигателе",text)

if __name__=="__main__":unittest.main()
