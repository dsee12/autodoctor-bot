import os
import sqlite3
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import advanced as a
import main as m
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey

class AdvancedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env=patch.object(m,"DB_PATH",Path(temp.name)/"test.db")
        env.start(); self.addCleanup(env.stop)
        admin=patch.dict(os.environ,{"ADMIN_TELEGRAM_ID":"12","SUPPORT_AGENT_IDS":"21"})
        admin.start(); self.addCleanup(admin.stop)
        m.init_db(); m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,mileage,created_at) VALUES(1,1,'My car','Toyota','Yaris','10000','test')")
            c.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(2,2,'Private other car','test')")
            c.execute("INSERT INTO diagnostics(id,user_id,car_id,symptoms,created_at) VALUES(1,1,1,'СТУК мотора','2026-01-01')")
            c.execute("INSERT INTO diagnostics(id,user_id,car_id,symptoms,created_at) VALUES(2,2,2,'СТУК confidential','2026-01-01')")
        self.msg=self.message(1)
        self.state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
    @staticmethod
    def message(uid,text=""):
        return SimpleNamespace(from_user=SimpleNamespace(id=uid,is_bot=False),chat=SimpleNamespace(id=uid,type="private"),
            text=text,answer=AsyncMock(),answer_document=AsyncMock())
    def test_promo_cap_and_bonus(self):
        with m.db() as c:
            c.execute("BEGIN IMMEDIATE")
            pid,code=a.create_promo(c,3,1,7,now=100)
            self.assertEqual(a.redeem_promo(c,1,code,now=101),("ok",3))
            self.assertEqual(a.redeem_promo(c,1,code,now=101),("claimed",0))
            self.assertEqual(a.redeem_promo(c,2,code,now=101),("invalid",0))
            self.assertEqual(a.promo_balance(c,1),3)
            self.assertTrue(a.spend_promo(c,1))
            self.assertEqual(a.promo_balance(c,1),2)
            self.assertFalse(a.spend_promo(c,2))
            self.assertNotEqual(c.execute("SELECT digest FROM promo_codes").fetchone()[0],code)
            pid,new=a.create_promo(c,1,1,1,now=100)
            self.assertEqual(a.redeem_promo(c,2,new,now=100+86400),("invalid",0))
        self.assertEqual(m.bonus_balance(1),2)
    async def test_owner_only(self):
        for uid in (1,21):
            msg=self.message(uid,"/newpromo 3 10 7")
            await m.owner_tools(msg,self.state)
            self.assertEqual(msg.answer.await_args.args[0],"Доступ закрыт.")
        msg=self.message(12,"/newpromo 3 10 7")
        await m.owner_tools(msg,self.state)
        self.assertIn("Промокод №",msg.answer.await_args.args[0])
        with m.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM promo_codes").fetchone()[0],1)
        msg=self.message(21)
        cb=SimpleNamespace(message=msg,from_user=msg.from_user,data="adm:health",answer=AsyncMock())
        await m.admin_action(cb,self.state,AsyncMock())
        self.assertEqual(msg.answer.await_args.args[0],"Доступ закрыт.")
    async def test_rating_private_and_replace(self):
        cb=SimpleNamespace(message=self.msg,from_user=self.msg.from_user,data="v3:rate:2:5",answer=AsyncMock())
        await m.advanced_callback(cb,self.state)
        self.assertIn("не найдено",cb.answer.await_args.args[0])
        cb.data="v3:rate:1:4"; await m.advanced_callback(cb,self.state)
        cb.data="v3:rate:1:5"; await m.advanced_callback(cb,self.state)
        with m.db() as c:
            self.assertEqual(tuple(c.execute("SELECT COUNT(*),AVG(score) FROM diagnosis_ratings").fetchone()),(1,5.0))
    def test_rate_and_search(self):
        with m.db() as c:
            self.assertTrue(a.rate_tool(c,1,"vin",2))
            self.assertTrue(a.rate_tool(c,1,"vin",2))
            self.assertFalse(a.rate_tool(c,1,"vin",2))
            self.assertTrue(a.rate_tool(c,2,"vin",2))
            rows=a.search_history(c,1,1,"стук")
            self.assertEqual(len(rows),1)
            self.assertNotIn("confidential",rows[0][-1])
            self.assertEqual(a.search_history(c,1,1,"%"),[])
    def test_stats_currencies_and_cycles(self):
        date=datetime.now(timezone.utc).date().isoformat()
        with m.db() as c:
            c.execute("INSERT INTO service_records(user_id,car_id,title,date,cost_minor,currency,mileage) VALUES(1,1,'Oil',?,1000,'EUR','10000')",(date,))
            c.execute("INSERT INTO service_records(user_id,car_id,title,date,cost_minor,currency) VALUES(2,2,'Private',?,999999,'EUR')",(date,))
            for km,ml,full in [(10000,30000,1),(10200,10000,0),(10400,20000,1)]:
                c.execute("INSERT INTO fuel_records(uid,car_id,km,ml,cost_minor,currency,full,created) VALUES(1,1,?,?,1000,'RUB',?,?)",(km,ml,full,date))
            months,costs=a.cost_history(c,1,1)
            self.assertEqual(len(months),6)
            self.assertEqual(costs["EUR"][(date[:7],"service")],1000)
            self.assertEqual(costs["RUB"][(date[:7],"fuel")],3000)
            self.assertEqual(a.fuel_cycles(c,1,1),[(10400,7.5)])
            self.assertEqual(a.mileage_history(c,1,1),[(date,10400)])
    async def test_search_and_parts(self):
        await m.advanced_screen(self.msg,self.state,1,"search")
        self.msg.text="стук"; await m.search_input(self.msg,self.state)
        self.assertIn("№1",self.msg.answer.await_args.args[0])
        self.assertNotIn("confidential",self.msg.answer.await_args.args[0])
        await m.advanced_screen(self.msg,self.state,1,"parts")
        self.msg.text="Фильтр <test>"; await m.parts_input(self.msg,self.state)
        text=self.msg.answer.await_args.args[0]
        self.assertIn("Toyota",text); self.assertIn("&lt;test&gt;",text); self.assertIn("не проверил совместимость",text)
    async def test_vin_disclosure_and_mock(self):
        self.msg.text="/vin"
        await m.advanced_command(self.msg,self.state)
        self.assertIn("передать",self.msg.answer.await_args.args[0])
        self.msg.text="invalid"
        with patch.object(a,"decode_vin",new=AsyncMock(return_value=([("Марка","Toyota")],False))) as decode:
            await m.vin_input(self.msg,self.state)
            decode.assert_not_awaited()
            self.msg.text="1N6ED1EK7VN610706"
            await m.vin_input(self.msg,self.state)
            decode.assert_awaited_once_with(self.msg.text)
            self.assertNotIn(self.msg.text,self.msg.answer.await_args.args[0])
            self.assertIn("частичное",self.msg.answer.await_args.args[0])
        self.assertIsNone(await self.state.get_state())
    async def test_health_aggregated_and_throttled(self):
        bot=AsyncMock()
        for _ in range(3): m.note_failure("analysis")
        await m.health_alerts(bot); await m.health_alerts(bot)
        self.assertEqual(bot.send_message.await_count,1)
        self.assertEqual(bot.send_message.await_args.args[0],12)
        await m.health_screen(self.msg)
        self.assertIn("Диагностика (внешний сервис): 3",self.msg.answer.await_args.args[0])
    async def test_panel_and_english(self):
        await m.advanced_screen(self.msg,self.state,1,"panelphoto")
        self.assertEqual(await self.state.get_state(),m.Diagnosis.media.state)
        self.assertIn("внешнему сервису",self.msg.answer.await_args.args[0])
        await m.advanced_screen(self.msg,self.state,1,"enlist:buy")
        self.assertIn("Used car inspection",self.msg.answer.await_args.args[0])
    def test_risk(self):
        self.assertTrue(m.critical_warnings("чек мигает"))
        self.assertTrue(m.critical_warnings("тормоза отказали"))
        self.assertFalse(m.critical_warnings("замена шин"))
        self.assertNotIn("можно ехать",m.analyze_symptoms("слабый свист"))
