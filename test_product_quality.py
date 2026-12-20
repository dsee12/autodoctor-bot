"""Driver journey, media quality, cross-client transaction and emergency regressions.
All fixtures are synthetic; no production DB, media, token, or provider call.
"""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey

import diagnostic_flow as driver
import garage_tools
import main as m
import media_tools


class IdentityAndSound(unittest.TestCase):
    def test_prefixed_ambiguous_names_are_not_invented(self):
        for text in ("У меня Toyota Camry или Corolla, стук",
                     "Моя машина Renault Logan либо Duster",
                     "У меня Нива, стук",
                     "Авто ВАЗ 2114 или ВАЗ 2115", "Toyota Camry, у друга ВАЗ 2114, стук"):
            with self.subTest(text=text):
                self.assertTrue(driver.ambiguous_vehicle(text))
                self.assertIsNone(driver.parse_vehicle(text, True))
        self.assertEqual(driver.parse_vehicle("У меня ВАЗ 2114, стук",True),("ВАЗ","2114","стук"))
        self.assertEqual(driver.parse_vehicle("Моя машина Toyota Camry, стук",True),("Toyota","Camry","стук"))

    def test_empty_and_generic_messages_do_not_consume_checks(self):
        for text in ("", "  ", "Привет!", "не знаю", "Что делать?", "машина", "…"):
            self.assertTrue(driver.needs_symptom_detail(text),text)
        for text in ("стук","ABS","P0300","трясёт","не заводится","скрип"):
            self.assertFalse(driver.needs_symptom_detail(text),text)

    def test_dc_offset_is_not_vehicle_sound(self):
        self.assertFalse(media_tools.measure(np.full(64000,.15)).startswith("Измерено"))
        t=np.arange(64000)/16000
        shifted=media_tools.measure(.1+.25*np.sin(2*np.pi*1200*t))
        self.assertIn("1200 Гц",shifted)
        self.assertGreater(shifted.features["stability"],.95)

    def test_majority_silence_rejected_but_half_audible_tone_measured(self):
        t=np.arange(16000*3)/16000
        tone=.2*np.sin(2*np.pi*1600*t)
        good=media_tools.measure(np.r_[tone,np.zeros_like(tone)])
        self.assertIn("1600 Гц",good)
        self.assertGreater(good.features["stability"],.9)
        self.assertFalse(media_tools.measure(np.r_[tone,np.zeros(16000*4)]).startswith("Измерено"))


class ProductJourney(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        for field,val in (("DB_PATH",Path(tmp.name)/"test.sqlite"),("MEDIA_DIR",Path(tmp.name)/"media")):
            ctx=patch.object(m,field,val);ctx.start();self.addCleanup(ctx.stop)
        ctx=patch.dict(os.environ,{"GROQ_API_KEY":"","BOT_TOKEN":"","PLUS_STARS":"99"});ctx.start();self.addCleanup(ctx.stop)
        m.MEDIA_DIR.mkdir();m.init_db()
        with m.db() as conn:
            conn.execute("INSERT INTO cars(id,user_id,name,make,model,year,engine,created_at) VALUES(1,1,'My car','ВАЗ','2114','2009','1.6','test')")
            m._save_selected(conn,1,1)
        self.day=datetime.now(timezone.utc).date().isoformat()
        self.msg=SimpleNamespace(from_user=SimpleNamespace(id=1),chat=SimpleNamespace(id=1,type="private"),answer=AsyncMock(),text="",caption=None)
        self.bot=AsyncMock()
        async def download(file_id,destination):destination.write_bytes(b"synthetic audio")
        self.bot.download.side_effect=download
        self.state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))

    def use_uid(self,uid):
        self.msg.from_user.id=uid;self.msg.chat.id=uid

    def records(self):
        with m.db() as conn:return conn.execute("SELECT COUNT(*) FROM diagnostics").fetchone()[0]

    async def test_no_car_sound_mode_survives_temporary_car_choice(self):
        self.use_uid(2)
        await m.quick_media(self.msg,self.state,mode=m.BTN_SOUND)
        self.assertEqual(await self.state.get_state(),m.Diagnosis.vehicle.state)
        self.msg.text="ВАЗ 2114";await m.diagnosis_vehicle_text(self.msg,self.state)
        await m.diagnosis_once(self.msg,self.state)
        data=await self.state.get_data()
        self.assertEqual(await self.state.get_state(),m.Diagnosis.media.state)
        self.assertEqual(data["mode"],m.BTN_SOUND)
        self.assertEqual(data["temporary_car"]["model"],"2114")
        self.assertIn("Пришли уже имеющиеся",self.msg.answer.await_args.args[0])
        self.assertIn("не сохраняется",self.msg.answer.await_args.args[0])

    async def test_no_car_photo_mode_discloses_consent_after_selection(self):
        self.use_uid(2)
        await m.quick_media(self.msg,self.state,mode=m.BTN_PHOTO)
        self.msg.text="Toyota Camry";await m.diagnosis_vehicle_text(self.msg,self.state)
        await m.diagnosis_once(self.msg,self.state)
        self.assertEqual((await self.state.get_data())["mode"],m.BTN_PHOTO)
        self.assertTrue((await self.state.get_data())["photo_ok"])
        self.assertIn("партнёру по обработке данных",self.msg.answer.await_args.args[0])

    async def test_obd_without_garage_can_use_temporary_vehicle(self):
        self.use_uid(2);await m.obd_start(self.msg,self.state)
        self.msg.text="ВАЗ 2114";await m.diagnosis_vehicle_text(self.msg,self.state)
        await m.diagnosis_once(self.msg,self.state)
        self.assertEqual(await self.state.get_state(),m.Diagnosis.symptoms.state)
        self.assertIn("Коды OBD-II",self.msg.answer.await_args.args[0])

    async def test_idle_audio_works_and_stays_local(self):
        self.msg.caption="Свист при запуске"
        with patch.object(m,"extract_media",return_value=("file","voice",".ogg",15)),patch.object(m,"sound",return_value="Измерено 5.0 с. Устойчивый тон."),patch.object(m,"analyze_with_groq",new_callable=AsyncMock) as external:
            await m.diagnosis_idle_media(self.msg,self.state,self.bot)
        external.assert_not_awaited();self.bot.download.assert_awaited_once()
        self.assertEqual(self.records(),1)
        self.assertEqual(m.used(1,"sound",self.day),1)

    async def test_idle_photo_does_not_download_before_consent(self):
        with patch.object(m,"extract_media",return_value=("file","photo",".jpg",15)):
            await m.diagnosis_idle_media(self.msg,self.state,self.bot)
        self.bot.download.assert_not_awaited()
        self.assertIn("Если согласен",self.msg.answer.await_args.args[0])
        self.assertEqual(self.records(),0)

    async def test_idle_file_without_car_retains_resend_instruction(self):
        self.use_uid(2);self.msg.caption="Свист"
        with patch.object(m,"extract_media",return_value=("file","voice",".ogg",15)):
            await m.diagnosis_idle_media(self.msg,self.state,self.bot)
        self.assertTrue((await self.state.get_data())["resend_media"])
        self.bot.download.assert_not_awaited()
        self.msg.caption=None;self.msg.text="ВАЗ 2114";await m.diagnosis_vehicle_text(self.msg,self.state)
        await m.diagnosis_once(self.msg,self.state)
        self.assertIn("Пришли его снова",self.msg.answer.await_args.args[0])

    async def test_urgent_text_is_free_even_when_quota_available(self):
        await self.state.set_state(m.Diagnosis.media)
        await self.state.update_data(car_id=1,symptoms="Педаль тормоза провалилась")
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"build_diagnosis_analysis",new_callable=AsyncMock) as build:
            await m.save_diagnosis(self.msg,self.state,self.bot)
        build.assert_not_awaited()
        self.assertEqual(m.used(1,"text",self.day),0);self.assertEqual(self.records(),0)
        self.assertIn("лимит не списан",self.msg.answer.await_args.args[0])
        self.assertIsNone(await self.state.get_state())

    async def test_fresh_danger_cannot_be_truncated_in_long_interview(self):
        await self.state.set_state(m.Diagnosis.media)
        await self.state.update_data(car_id=1,symptoms="шум "*200)
        self.msg.text="Педаль тормоза провалилась";await m.diagnosis_invalid(self.msg,self.state)
        self.assertIn("не продолжай движение",self.msg.answer.await_args.args[0])
        self.assertIn("лимит не списан",self.msg.answer.await_args.args[0])
        self.assertIsNone(await self.state.get_state())
        self.assertEqual(m.used(1,"text",self.day),0)

    async def test_urgent_caption_before_invalid_file_size(self):
        self.msg.caption="Потерял тормоза"
        with patch.object(m,"extract_media",return_value=("file","voice",".ogg",100*1024*1024)):
            await m.diagnosis_idle_media(self.msg,self.state,self.bot)
        self.bot.download.assert_not_awaited()
        self.assertIn("не продолжай движение",self.msg.answer.await_args.args[0])
        self.assertEqual(m.used(1,"sound",self.day),0)

    async def test_incomplete_report_is_not_charged(self):
        await self.state.update_data(car_id=1,symptoms="Не знаю")
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"build_diagnosis_analysis",new_callable=AsyncMock) as build:
            await m.save_diagnosis(self.msg,self.state,self.bot)
        build.assert_not_awaited()
        self.assertEqual(m.used(1,"text",self.day),0);self.assertEqual(self.records(),0)

    async def test_unknown_answer_not_added_as_symptom(self):
        await self.state.set_state(m.Diagnosis.media);await self.state.update_data(car_id=1,symptoms="Свист при запуске")
        self.msg.text="Не знаю";await m.diagnosis_invalid(self.msg,self.state)
        self.assertEqual((await self.state.get_data())["symptoms"],"Свист при запуске")

    async def test_busy_media_worker_does_not_queue_download_or_charge(self):
        await self.state.update_data(car_id=1,symptoms="Свист")
        with patch.object(m,"extract_media",return_value=("file","voice",".ogg",15)),patch.object(m,"MEDIA_SLOTS",SimpleNamespace(locked=lambda:True)):
            await m.save_diagnosis(self.msg,self.state,self.bot)
        self.bot.download.assert_not_awaited()
        self.assertIn("Лимит не списан",self.msg.answer.await_args.args[0])
        self.assertEqual(self.records(),0)

    async def test_vehicle_changed_before_description_requires_fresh_confirmation(self):
        await m.diagnosis_start(self.msg,self.state)
        with m.db() as conn:conn.execute("UPDATE cars SET model='2115' WHERE id=1")
        self.msg.text="Свист";await m.diagnosis_symptoms(self.msg,self.state)
        self.assertEqual(await self.state.get_state(),m.Diagnosis.vehicle.state)
        self.assertEqual((await self.state.get_data())["symptoms"],"Свист")
        self.assertIn("Автомобиль изменён",self.msg.answer.await_args_list[-2].args[0])
        self.assertEqual(self.records(),0)

    async def test_vehicle_changed_before_upload_never_downloads_or_bills(self):
        await m.quick_media(self.msg,self.state,mode=m.BTN_SOUND)
        with m.db() as conn:conn.execute("UPDATE cars SET engine='1.5' WHERE id=1")
        with patch.object(m,"extract_media",return_value=("file","voice",".ogg",15)):
            await m.save_diagnosis(self.msg,self.state,self.bot)
        self.bot.download.assert_not_awaited();self.assertEqual(m.used(1,"sound",self.day),0)
        self.assertEqual(await self.state.get_state(),m.Diagnosis.vehicle.state)
        self.assertTrue((await self.state.get_data())["resend_media"])

    async def test_chat_car_edit_during_analysis_rolls_back_charge(self):
        await self.state.update_data(car_id=1,symptoms="Шум при запуске")
        async def changing(*a,**kw):
            with m.db() as conn:conn.execute("UPDATE cars SET model='2115' WHERE id=1")
            return "Синтетический результат"
        with patch.object(m,"extract_media",return_value=None),patch.object(m,"build_diagnosis_analysis",side_effect=changing):
            await m.save_diagnosis(self.msg,self.state,self.bot)
        self.assertEqual(m.used(1,"text",self.day),0);self.assertEqual(self.records(),0)
        self.assertIn("Автомобиль изменён",self.msg.answer.await_args.args[0])

    async def test_web_car_deleted_during_analysis_no_charge(self):
        async def changing(*a,**kw):
            with m.db() as conn:conn.execute("DELETE FROM cars WHERE id=1")
            return "Синтетический результат"
        engine=garage_tools.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,changing,asyncio.Semaphore(1))
        with self.assertRaises(driver.VehicleChanged):
            await engine.run(1,1,"text","Шум при запуске","a"*32,False)
        self.assertEqual(m.used(1,"text",self.day),0);self.assertEqual(self.records(),0)

    async def test_web_mileage_update_during_analysis_is_harmless(self):
        async def changing(*a,**kw):
            with m.db() as conn:conn.execute("UPDATE cars SET mileage='120001',name='Новое имя' WHERE id=1")
            return "Синтетический результат"
        engine=garage_tools.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,changing,asyncio.Semaphore(1))
        result=await engine.run(1,1,"text","Шум при запуске","b"*32,False)
        self.assertTrue(result["saved"]);self.assertEqual(self.records(),1)
        self.assertEqual(m.used(1,"text",self.day),1)

    async def test_web_critical_with_photo_no_consent_no_decode(self):
        build=AsyncMock()
        engine=garage_tools.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,build,asyncio.Semaphore(1))
        result=await engine.run(1,1,"photo","Потерял тормоза","c"*32,False,path=Path("never-open-this"),digest="test")
        self.assertTrue(result["critical"]);self.assertFalse(result["saved"])
        build.assert_not_awaited();self.assertEqual(m.used(1,"photo",self.day),0)


class FullJournal(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        ctx=patch.object(m,"DB_PATH",Path(tmp.name)/"test.sqlite");ctx.start();self.addCleanup(ctx.stop)
        m.init_db()
        with m.db() as conn:
            conn.execute("INSERT INTO cars(id,user_id,name,make,model,created_at) VALUES(1,1,'My car','ВАЗ','2114','test')")
            conn.execute("INSERT INTO cars(id,user_id,name,make,model,created_at) VALUES(2,2,'Other','Toyota','Camry','test')")
            for i in range(35):
                conn.execute("INSERT INTO service_records(user_id,car_id,title,details,date) VALUES(1,1,?,?,?)",(f"Ремонт {i}",f"Детали {i}","2026-12-20"))
            conn.execute("INSERT INTO service_records(user_id,car_id,title,details,date) VALUES(1,1,'Замена МАСЛА','Старый фильтр','2025-01-03')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,details,date) VALUES(2,2,'ЧУЖАЯ ЗАПИСЬ','secret','2026-12-20')")
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,analysis,created_at) VALUES(1,1,'Стук','<b>Результат</b>','2026-12-19')")
            conn.execute("INSERT INTO fuel_records(uid,car_id,km,ml,cost_minor,currency,full,created) VALUES(1,1,120000,40000,200000,'RUB',1,'2026-12-19')")
    def query(self,**kwargs):
        with m.db() as c:return garage_tools.history_page(c,1,1,**kwargs)
    def test_paginated_full_journal_stable_under_insertion(self):
        page=self.query();self.assertEqual(len(page["records"]),15)
        seen=[r["title"] for r in page["records"]]
        with m.db() as conn:
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'NEWER','2026-12-20')")
        while page["next"] is not None:
            page=self.query(cursor=page["next"])
            seen.extend(r["title"] for r in page["records"])
        self.assertEqual(len(seen),38);self.assertEqual(len(set(seen)),38)
        self.assertIn("Замена МАСЛА",seen);self.assertNotIn("ЧУЖАЯ ЗАПИСЬ",seen);self.assertNotIn("NEWER",seen)
    def test_unicode_literal_search_date_filter_and_private_results(self):
        r=self.query(query="масла");self.assertEqual([x["title"] for x in r["records"]],["Замена МАСЛА"])
        r=self.query(query="03.01.2025");self.assertEqual(len(r["records"]),1)
        self.assertFalse(self.query(query="ЧУЖАЯ")["records"]);self.assertFalse(self.query(query="%")["records"])
        r=self.query(category="diag");self.assertEqual(r["records"][0]["detail"],"Результат")
        r=self.query(category="fuel");self.assertEqual(r["records"][0]["mileage"],120000)
        with m.db() as conn:
            with self.assertRaises(ValueError):garage_tools.history_page(conn,2,1)
    def test_invalid_cursor_and_categories_fail_closed(self):
        for cursor in ({"id":1},["2026","fake",1],["x","diag",True],["x"*65,"diag",1]):
            with self.assertRaises(ValueError):self.query(cursor=cursor)
        with self.assertRaises(ValueError):self.query(category="nonexistent")

if __name__=="__main__":unittest.main()
