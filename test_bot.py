import os
import tempfile
import unittest
import wave
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
from PIL import Image

import main as m
import media_tools as media


class BotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.object(m, "DB_PATH", self.root / "test.db")
        env.start()
        self.addCleanup(env.stop)
        admin = patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":"", "SUPPORT_AGENT_IDS":""})
        admin.start()
        self.addCleanup(admin.stop)
        m.init_db()
        m.init_db()
        with m.db() as conn:
            conn.execute("INSERT INTO cars(user_id,name,mileage,created_at) VALUES(1,'Car','999','test')")
            m._save_selected(conn, 1, 1)
        self.msg = SimpleNamespace(from_user=SimpleNamespace(id=1), chat=SimpleNamespace(id=1),
                                   date=datetime.now(timezone.utc), answer=AsyncMock(),
                                   answer_document=AsyncMock())

    def test_owner_binding(self):
        import contextlib
        with contextlib.chdir(self.root), patch.dict(os.environ):
            os.environ.pop("ADMIN_TELEGRAM_ID",None)
            invite = Path(".env.admin-invite")
            invite.write_text("1 Tester")
            self.msg.from_user.username = "tester"
            self.msg.from_user.is_bot = False
            self.msg.chat.type = "private"
            self.msg.forward_origin = self.msg.sender_chat = None
            self.assertFalse(m.bind_owner(self.msg))
            invite.write_text("4102444800 Tester")
            self.msg.from_user.username = "unrelated"
            self.assertFalse(m.bind_owner(self.msg))
            self.msg.from_user.username = "TESTER"
            self.assertTrue(m.bind_owner(self.msg))
            self.assertEqual(m.admin_id(),1)
            self.assertFalse(invite.exists())
            self.msg.chat.id = self.msg.from_user.id = 2
            self.assertFalse(m.bind_owner(self.msg))
            self.assertEqual(m.admin_id(),1)

    async def test_no_admin_default(self):
        await m.admin_panel(self.msg, AsyncMock(), AsyncMock())
        self.msg.answer.assert_awaited_once_with("Доступ закрыт.")

    @patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":"12"})
    async def test_hidden_tickets(self):
        cb = SimpleNamespace(message=self.msg,from_user=self.msg.from_user,data="adm:view:1",answer=AsyncMock())
        await m.admin_action(cb,AsyncMock(),AsyncMock())
        self.msg.answer.assert_not_awaited()
        cb.answer.assert_awaited_once_with("Доступ закрыт.",show_alert=True)

    @patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":"12"})
    async def test_inbox(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        bot = AsyncMock()
        self.msg.bot = bot
        self.msg.text = "Пример <test>"
        state = m.FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=10,chat_id=12,user_id=12))
        await m.ticket(self.msg,state)
        await m.alert_admin(bot)
        self.assertEqual(bot.send_message.await_count,1)
        self.assertEqual(bot.send_message.await_args.args[0],12)
        self.msg.from_user.id = self.msg.chat.id = 12
        cb = SimpleNamespace(message=self.msg,from_user=self.msg.from_user,data="adm:reply:1",answer=AsyncMock())
        await m.admin_action(cb,state,bot)
        self.msg.text = "Ответ <test>"
        await m.reply_draft(self.msg,state)
        cb.data="adm:send:"+(await state.get_data())["nonce"]
        bot.send_message.side_effect=RuntimeError()
        await m.admin_action(cb,state,bot)
        self.assertIsNone(m.get_ticket(1)["reply"])
        bot.send_message.side_effect=None
        await m.admin_action(cb,state,bot)
        await m.admin_action(cb,state,bot)
        self.assertEqual(bot.send_message.await_count,3)
        self.assertEqual(bot.send_message.await_args.args[0],1)
        self.assertEqual(m.get_ticket(1)["reply"],self.msg.text)

    @patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":"12", "SUPPORT_AGENT_IDS":"21,invalid,0"})
    async def test_support_role(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        m.init_db()
        self.assertEqual(m.support_ids(), {21})
        self.assertEqual(m.admin_id(),12)
        self.assertFalse(m.can_support(1))
        self.msg.from_user.id = self.msg.chat.id = 21
        state = m.FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=10,chat_id=21,user_id=21))
        bot=AsyncMock()
        await m.admin_panel(self.msg,state,bot)
        self.assertIn("поддержка",self.msg.answer.await_args.args[0])
        self.assertNotIn("Баланс",self.msg.answer.await_args.args[0])
        keys=self.msg.answer.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual({x.callback_data for row in keys for x in row},{"adm:open:0","adm:done:0"})
        # The callback message comes from the bot, not the operator.
        callback_msg=SimpleNamespace(chat=self.msg.chat,from_user=SimpleNamespace(id=10),answer=AsyncMock())
        cb=SimpleNamespace(message=callback_msg,from_user=self.msg.from_user,data="adm:home",answer=AsyncMock())
        await m.admin_action(cb,state,bot)
        self.assertIn("поддержка",callback_msg.answer.await_args.args[0])
        bot.get_my_star_balance.assert_not_awaited()
        self.msg.text="/limit 5 100"
        await m.admin_limit(self.msg,state)
        self.assertIsNone(m.personal_limit(5))
        self.msg.text="/supportgrant 5"
        await m.manage_support(self.msg,state)
        self.assertFalse(m.can_support(5))
        with m.db() as conn:
            conn.execute("INSERT INTO tickets(uid,body,created) VALUES(1,'Тест обращения','2026-01-01')")
        await m.alert_admin(bot)
        self.assertEqual({x.args[0] for x in bot.send_message.await_args_list},{12,21})
        cb.data="adm:view:1"
        await m.admin_action(cb,state,bot)
        self.assertIn("Тест обращения",callback_msg.answer.await_args.args[0])
        cb.data="adm:reply:1"
        await m.admin_action(cb,state,bot)
        self.msg.text="Тест ответа"
        await m.reply_draft(self.msg,state)
        cb.data="adm:send:"+(await state.get_data())["nonce"]
        await m.admin_action(cb,state,bot)
        self.assertEqual(m.get_ticket(1)["reply"],"Тест ответа")
        self.assertEqual(bot.send_message.await_args.args[0],1)
        with m.db() as conn:
            conn.execute("INSERT INTO tickets(uid,body,created) VALUES(1,'Другое обращение','2026-01-01')")
        cb.data="adm:reply:2"
        await m.admin_action(cb,state,bot)
        await m.reply_draft(self.msg,state)
        cb.data="adm:send:"+(await state.get_data())["nonce"]
        owner=SimpleNamespace(chat=SimpleNamespace(id=12,type="private"),
                              from_user=SimpleNamespace(id=12),text="/supportrevoke 21",answer=AsyncMock())
        await m.manage_support(owner,AsyncMock())
        m.init_db()
        self.assertFalse(m.can_support(21))
        await m.admin_action(cb,state,bot)
        self.assertIsNone(m.get_ticket(2)["reply"])
        self.assertEqual(cb.answer.await_args.args[0],"Доступ закрыт.")
        owner.text="/supportgrant 21"
        await m.manage_support(owner,AsyncMock())
        self.assertTrue(m.can_support(21))
        self.msg.chat.id=-100
        cb.data="adm:view:2"
        await m.admin_action(cb,state,bot)
        self.assertEqual(cb.answer.await_args.args[0],"Доступ закрыт.")

    async def test_dashboard(self):
        bot = AsyncMock()
        bot.get_my_star_balance.return_value = SimpleNamespace(amount=77,nanostar_amount=None)
        await m.dashboard(self.msg,bot)
        self.assertIn("77 ⭐", self.msg.answer.await_args.args[0])

    def test_owner(self):
        self.assertEqual(m.selected_car(1)["id"], 1)
        self.assertFalse(m.set_selected_car(2, 1))
        self.assertFalse(m.delete_car(2, 1))
        self.assertIsNone(m.get_car(2, 1))

    def test_plan(self):
        self.assertEqual(m.parse_plan("1000 Фильтр"), ("Фильтр", None, 1000))
        self.assertRaises(ValueError, m.parse_plan, "31.02.2099 ТО")
        self.assertEqual(m.parse_plan("01.03.2099 ТО")[1], "2099-03-01")

    async def test_due(self):
        bot = AsyncMock()
        with m.db() as conn:
            conn.execute("INSERT INTO maintenance(car_id,title,km) VALUES(1,'ТО',1000)")
        await m.notify_due(bot)
        bot.send_message.assert_not_called()
        with m.db() as conn:
            conn.execute("UPDATE cars SET mileage='1000'")
        await m.notify_due(bot)
        await m.notify_due(bot)
        bot.send_message.assert_awaited_once()
        self.assertTrue(m.delete_car(1,1))
        with m.db() as conn:
            self.assertIsNone(conn.execute("SELECT * FROM maintenance").fetchone())

    async def test_paid(self):
        p = SimpleNamespace(currency="XTR", total_amount=50, invoice_payload="plus30:1:50",
                            telegram_payment_charge_id="test")
        self.msg.successful_payment, self.msg.refunded_payment = p, None
        await m.paid(self.msg)
        await m.paid(self.msg)
        self.assertEqual(m.expiry(1), int(self.msg.date.timestamp()) + 2592000)
        self.msg.successful_payment, self.msg.refunded_payment = None, p
        await m.paid(self.msg)
        self.assertEqual(m.expiry(1), 0)

    @patch.dict(os.environ, {"PLUS_STARS":"99"})
    async def test_checkout(self):
        q = SimpleNamespace(from_user=self.msg.from_user, currency="XTR", total_amount=99,
                            invoice_payload=m.invoice_id(1,99), answer=AsyncMock())
        await m.checkout(q)
        self.assertFalse(q.answer.await_args.kwargs["ok"])
        cb = SimpleNamespace(from_user=self.msg.from_user, answer=AsyncMock(), message=self.msg)
        bot = AsyncMock()
        bot.create_invoice_link.return_value = "https://t.me/example"
        await m.subscribe(cb, bot)
        call = bot.create_invoice_link.await_args.kwargs
        self.assertEqual(call["subscription_period"],2592000)
        self.assertEqual(call["prices"][0].amount,99)
        for payload, ok in [(m.invoice_id(2,99),False),(m.invoice_id(1,99),True),(m.invoice_id(1,99),False)]:
            q.invoice_payload = payload
            await m.checkout(q)
            self.assertEqual(q.answer.await_args.kwargs["ok"],ok)

    @patch.dict(os.environ, {"PLUS_STARS":"99"})
    async def test_recurring(self):
        self.assertEqual([m.allowance(1,k) for k in m.LIMITS],[3,1,1,1])
        until = int(self.msg.date.timestamp())+m.PERIOD
        p = SimpleNamespace(currency="XTR",total_amount=99,invoice_payload=m.invoice_id(1,99),
            telegram_payment_charge_id="first",subscription_expiration_date=until,is_first_recurring=True)
        self.msg.successful_payment, self.msg.refunded_payment = p, None
        await m.paid(self.msg)
        await m.paid(self.msg)
        self.assertEqual(m.expiry(1),until)
        self.assertEqual([m.allowance(1,k) for k in m.LIMITS],[30,15,15,10])
        self.assertEqual(m.expiry(2),0)
        p.telegram_payment_charge_id="second"
        p.is_first_recurring=False
        p.subscription_expiration_date += m.PERIOD
        await m.paid(self.msg)
        bot = AsyncMock()
        await m.stop_pro(self.msg, bot, AsyncMock())
        bot.edit_user_star_subscription.assert_awaited_once_with(user_id=1,telegram_payment_charge_id="first",is_canceled=True)
        self.assertEqual(m.expiry(1),until+m.PERIOD)
        self.msg.successful_payment, self.msg.refunded_payment = None,p
        await m.paid(self.msg)
        self.assertEqual(m.expiry(1),until)

    async def test_support(self):
        self.msg.text = "Помощь"
        await m.ticket(self.msg, AsyncMock())
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT uid FROM tickets").fetchone()[0],1)

    async def test_export(self):
        with m.db() as conn:
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'ТО','today')")
        with patch.dict(os.environ, {"PLUS_STARS":""}):
            await m.export_history(self.msg, AsyncMock())
        self.assertIn("ТО", self.msg.answer_document.await_args.args[0].data.decode())

    def test_sound(self):
        p = self.root / "tone.wav"
        with wave.open(str(p), "wb") as w:
            w.setparams((1,2,16000,0,"NONE",""))
            w.writeframes((15000*np.sin(np.arange(48000)*2*np.pi*1200/16000)).astype("<i2").tobytes())
        self.assertIn("1200 Гц", media.sound(p))

    @patch.dict(os.environ, {"PLUS_STARS":"99", "GROQ_API_KEY":""})
    async def test_personal_limits(self):
        with m.db() as conn:
            conn.execute("INSERT INTO personal_limits VALUES(1,100)")
        m.init_db()
        self.assertEqual([m.allowance(1,k) for k in m.LIMITS],[100,100,100,1])
        self.assertEqual([m.allowance(2,k) for k in m.LIMITS],[3,1,1,1])
        self.assertEqual(m.expiry(1),0)
        await m.plus(self.msg, AsyncMock())
        self.assertIn("по 100", self.msg.answer.await_args.args[0])
        day = datetime.now(timezone.utc).date().isoformat()
        with m.db() as conn:
            conn.execute("INSERT INTO daily_usage VALUES(?,?,?,99)",(1,"text",day))
        state = AsyncMock()
        state.get_data.return_value = {"car_id":1,"symptoms":"шум на ходу"}
        self.msg.caption = None
        with patch.object(m, "extract_media", return_value=None):
            for _ in range(2):
                await m.save_diagnosis(self.msg, state, AsyncMock())
        self.assertEqual(m.used(1,"text",day),100)
        self.assertIn("лимит", self.msg.answer.await_args.args[0])

    @patch.dict(os.environ, {"PLUS_STARS":"99", "GROQ_API_KEY":""})
    async def test_daily_quota(self):
        state = AsyncMock()
        state.get_data.return_value = {"car_id":1,"symptoms":"шум на ходу"}
        self.msg.caption = None
        with patch.object(m, "extract_media", return_value=None):
            for _ in range(4):
                await m.save_diagnosis(self.msg, state, AsyncMock())
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM diagnostics").fetchone()[0],3)
        self.assertIn("лимит", self.msg.answer.await_args.args[0])
        day = datetime.now(timezone.utc).date().isoformat()
        self.assertEqual(m.used(1,"text",day),3)
        self.assertEqual(m.used(1,"photo",day),0)
        self.assertEqual(m.used(2,"text",day),0)

    def test_quality(self):
        self.assertIn("тихо", media.measure(np.zeros(48000)))
        self.assertIn("Перегрузка", media.measure(np.ones(48000)))
        self.assertIn("короткая", media.measure(np.zeros(200)))

    def test_photo(self):
        p = self.root / "sample.png"
        Image.new("RGB", (1920,1080)).save(p)
        self.assertTrue(media.preview(p).startswith("data:image/jpeg;base64,"))
        p.write_bytes(b"not an image")
        self.assertRaises(OSError, media.preview, p)

    def test_risk(self):
        self.assertIn("🚨", m.analyze_symptoms("Педаль тормоза провалилась"))

    def test_menu(self):
        with patch.object(m,"MINIAPP_READY",False):
            self.assertEqual({b.text for row in m.main_keyboard().keyboard for b in row}, m.MENU_BUTTONS - {m.BTN_CANCEL, "⭐ Плюс",m.BTN_APP})
        with patch.object(m,"MINIAPP_READY",True):
            self.assertEqual({b.text for row in m.main_keyboard().keyboard for b in row}, m.MENU_BUTTONS - {m.BTN_CANCEL, "⭐ Плюс"})

    def test_paginated_history_and_ownership(self):
        with m.db() as conn:
            conn.execute("INSERT INTO cars(user_id,name,created_at) VALUES(2,'Private','now')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(2,2,'Hidden','2099-01-01')")
            for i in range(7):
                conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,?,?)",
                             (f"ТО {i}",f"2025-01-{i+1:02}"))
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at,analysis) VALUES(1,1,'Шум','2026-01-01','полный результат')")
        rows1, total, page, last = m.history_page(1)
        rows2, _, page2, _ = m.history_page(1,1)
        self.assertEqual((total,page,last,page2),(8,0,1,1))
        self.assertEqual(len(rows1)+len(rows2),8)
        self.assertEqual(rows1[0]["kind"],"d")
        self.assertEqual(m.history_detail(1,"d",rows1[0]["id"])["analysis"],"полный результат")
        self.assertIsNone(m.history_detail(1,"s",1))
        self.assertIsNone(m.history_detail(2,"d",rows1[0]["id"]))
        self.assertEqual(m.history_page(1,100)[2],1)

    @patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":"12", "PLUS_STARS":"99"})
    async def test_admin_personal_allowance(self):
        self.msg.text="/limit 2 100"
        await m.admin_limit(self.msg,AsyncMock())
        self.assertIsNone(m.personal_limit(2))
        self.msg.chat.id=self.msg.from_user.id=12
        await m.admin_limit(self.msg,AsyncMock())
        self.assertEqual([m.allowance(2,k) for k in m.LIMITS],[100,100,100,1])
        self.assertEqual(m.expiry(2),0)
        self.msg.text="/limit 2 101"
        await m.admin_limit(self.msg,AsyncMock())
        self.assertEqual(m.personal_limit(2),100)
        self.msg.text="/limit 2 0"
        await m.admin_limit(self.msg,AsyncMock())
        self.assertIsNone(m.personal_limit(2))

    @patch.dict(os.environ, {"PLUS_STARS":"99"})
    async def test_limits_view(self):
        day=datetime.now(timezone.utc).date().isoformat()
        with m.db() as conn:
            conn.execute("INSERT INTO daily_usage VALUES(?,?,?,?)",(1,"text",day,2))
        await m.my_limits(self.msg,AsyncMock())
        text=self.msg.answer.await_args.args[0]
        self.assertIn("осталось 1 из 3",text)
        self.assertIn("Гараж — 1 из 1",text)

    @patch.dict(os.environ, {"PLUS_STARS":"99"})
    async def test_warning_even_with_exhausted_quota(self):
        day=datetime.now(timezone.utc).date().isoformat()
        with m.db() as conn:
            conn.execute("INSERT INTO daily_usage VALUES(?,?,?,?)",(1,"text",day,3))
        state=AsyncMock()
        state.get_data.return_value={"car_id":1,"symptoms":"Педаль тормоза\nпровалилась"}
        self.msg.caption=None
        with patch.object(m,"extract_media",return_value=None):
            await m.save_diagnosis(self.msg,state,AsyncMock())
        self.assertIn("🚨",self.msg.answer.await_args_list[0].args[0])
        self.assertIn("лимит",self.msg.answer.await_args.args[0])
        self.assertEqual(m.used(1,"text",day),3)

    @patch.dict(os.environ, {"PLUS_STARS":"99","GROQ_API_KEY":""})
    async def test_invalid_audio_leaves_no_files_or_usage(self):
        state=AsyncMock()
        state.get_data.return_value={"car_id":1}
        self.msg.caption="Непонятный шум"
        bot=AsyncMock()
        async def download(file_id,destination):
            destination.write_bytes(b"bad")
        bot.download.side_effect=download
        media_dir=self.root/"media"; media_dir.mkdir()
        with patch.object(m,"MEDIA_DIR",media_dir), patch.object(m,"extract_media",return_value=("id","voice",".ogg",3)), patch.object(m,"sound",return_value="Слишком короткая запись."):
            await m.save_diagnosis(self.msg,state,bot)
        self.assertEqual(list(media_dir.iterdir()),[])
        self.assertEqual(m.used(1,"sound",datetime.now(timezone.utc).date().isoformat()),0)
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM diagnostics").fetchone()[0],0)
        self.assertIn("Лимит не списан",self.msg.answer.await_args.args[0])

    @patch.dict(os.environ, {"PLUS_STARS":"99","GROQ_API_KEY":""})
    async def test_photo_api_unavailable_does_not_consume_quota(self):
        state=AsyncMock()
        state.get_data.return_value={"car_id":1,"photo_ok":True}
        self.msg.caption="Фото детали"
        bot=AsyncMock()
        async def download(file_id,destination):
            destination.write_bytes(b"fake")
        bot.download.side_effect=download
        media_dir=self.root/"media"; media_dir.mkdir()
        with patch.object(m,"MEDIA_DIR",media_dir), patch.object(m,"extract_media",return_value=("id","photo",".jpg",4)), patch.object(m,"preview",return_value="data:image/jpeg;base64,abc"):
            await m.save_diagnosis(self.msg,state,bot)
        self.assertEqual(list(media_dir.iterdir()),[])
        self.assertEqual(m.used(1,"photo",datetime.now(timezone.utc).date().isoformat()),0)
        self.assertIn("недоступно",self.msg.answer.await_args.args[0])

    @patch.dict(os.environ, {"PLUS_STARS":"99","GROQ_API_KEY":""})
    async def test_valid_audio_combines_caption_and_symptoms(self):
        state=AsyncMock()
        state.get_data.return_value={"car_id":1,"symptoms":"Шум на холостых"}
        self.msg.caption="При прогреве исчезает"
        bot=AsyncMock()
        async def download(file_id,destination):
            destination.write_bytes(b"audio")
        bot.download.side_effect=download
        media_dir=self.root/"media"; media_dir.mkdir()
        with patch.object(m,"MEDIA_DIR",media_dir), patch.object(m,"extract_media",return_value=("id","voice",".ogg",5)), patch.object(m,"sound",return_value="Измерено 5.0 с. Устойчивый тон."):
            await m.save_diagnosis(self.msg,state,bot)
        self.assertEqual(len(list(media_dir.iterdir())),1)
        with m.db() as conn:
            row=conn.execute("SELECT symptoms,analysis FROM diagnostics").fetchone()
        self.assertIn("Шум на холостых",row["symptoms"])
        self.assertIn("При прогреве исчезает",row["symptoms"])
        self.assertIn("Измерено",row["analysis"])
        self.assertEqual(m.used(1,"sound",datetime.now(timezone.utc).date().isoformat()),1)

    def test_full_snapshot_contains_private_data(self):
        import sqlite3
        with m.db() as conn:
            conn.execute("INSERT INTO personal_limits VALUES(1,100)")
        snapshot=m.save_full_backup()
        self.assertTrue(snapshot.is_file())
        conn=sqlite3.connect(snapshot)
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(conn.execute("SELECT daily FROM personal_limits WHERE uid=1").fetchone()[0],100)
        finally:
            conn.close()
        self.assertEqual(snapshot.stat().st_mode & 0o777,0o600)
        self.assertEqual(m.save_full_backup(),snapshot)

    async def test_long_unicode_messages(self):
        text="<b>Длинный результат</b>\n"+"🚗"*3700
        await m.send_long(self.msg,text)
        self.assertGreater(self.msg.answer.await_count,1)
        for call in self.msg.answer.await_args_list:
            self.assertLessEqual(len(call.args[0].encode("utf-16-le"))//2,3600)
            self.assertIsNone(call.kwargs["parse_mode"])
            self.assertNotIn("<b>",call.args[0])

    async def test_service_delete_requires_confirmation(self):
        with m.db() as conn:
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'Масло','today')")
        callback=SimpleNamespace(data="svc:del:1",from_user=self.msg.from_user,message=self.msg,answer=AsyncMock())
        await m.service_delete_ask(callback)
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM service_records").fetchone()[0],1)
        callback.data="svc:delok:1"
        callback.from_user.id=2
        await m.service_delete(callback)
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM service_records").fetchone()[0],1)
        callback.from_user.id=1
        await m.service_delete(callback)
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM service_records").fetchone()[0],0)

    def test_service_cost_and_date_parsing(self):
        self.assertEqual(m.parse_service_cost("12 500,50 ₽"),(1250050,"RUB"))
        self.assertEqual(m.parse_service_cost("25.75 EUR"),(2575,"EUR"))
        self.assertEqual(m.parse_service_cost("10 $"),(1000,"USD"))
        self.assertEqual(m.parse_service_cost("700"),(70000,"RUB"))
        self.assertEqual(m.parse_service_cost("—"),(None,None))
        self.assertEqual(m.fmt_cost(1250050,"RUB"),"12 500,50 ₽")
        for bad in ["-10 ₽","1,234 ₽","100000001 RUB","10 GBP","abc"]:
            with self.assertRaises(ValueError):
                m.parse_service_cost(bad)
        self.assertEqual(m.parse_service_date("15.06.2020"),"2020-06-15")
        self.assertEqual(m.parse_service_date("Сегодня"),datetime.now(timezone.utc).date().isoformat())
        for bad in ["31.02.2020","01.01.2099","вчера"]:
            with self.assertRaises(ValueError):
                m.parse_service_date(bad)

    async def test_service_cost_date_workflow(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        state=m.FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        await state.set_state(m.Service.mileage)
        await state.update_data(car_id=1,title="Масло",details="Фильтр")
        self.msg.text="1250"
        await m.service_mileage(self.msg,state)
        self.assertEqual(await state.get_state(),m.Service.cost.state)
        self.msg.text="15,20 EUR"
        await m.service_cost(self.msg,state)
        self.assertEqual(await state.get_state(),m.Service.date.state)
        self.msg.text="12.01.2020"
        await m.service_date(self.msg,state)
        with m.db() as conn:
            row=conn.execute("SELECT * FROM service_records").fetchone()
        self.assertEqual((row["date"],row["cost_minor"],row["currency"],row["mileage"]),
                         ("2020-01-12",1520,"EUR","1250"))
        self.assertEqual(m.selected_car(1)["mileage"],"1250")
        self.assertEqual(m.service_totals(1,1),[("EUR",1520)])
        self.assertIsNone(await state.get_state())

    def test_service_totals_separate_currencies_and_owner(self):
        with m.db() as conn:
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date,cost_minor,currency) VALUES(1,1,'A','2020-01-01',1000,'EUR')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date,cost_minor,currency) VALUES(1,1,'B','2020-01-01',2000,'RUB')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date,cost_minor,currency) VALUES(1,1,'C','2020-01-01',3000,'EUR')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'Старая','2020-01-01')")
        self.assertEqual(m.service_totals(1,1),[("EUR",4000),("RUB",2000)])
        self.assertEqual(m.service_totals(2,1),[])
        m.init_db()
        self.assertEqual(m.service_totals(1,1),[("EUR",4000),("RUB",2000)])

    def test_combined_plan_input(self):
        self.assertEqual(m.parse_plan("01.03.2099 125000 Замена масла"),("Замена масла","2099-03-01",125000))
        self.assertEqual(m.parse_plan("125000 ТО"),("ТО",None,125000))
        self.assertRaises(ValueError,m.parse_plan,"01.03.2099 99999999 ТО")
        self.assertRaises(ValueError,m.parse_plan,"125000")

    def test_multiple_plans_legacy_and_owner(self):
        with m.db() as conn:
            conn.execute("INSERT INTO maintenance(car_id,title,km) VALUES(1,'Старая задача',1500)")
        self.assertEqual(m.add_plan(1,1,"Масло",None,2000),"added")
        self.assertEqual(m.add_plan(1,1,"масло",None,2000),"duplicate")
        self.assertEqual(m.add_plan(1,1,"Фильтр","2099-01-01",3000),"added")
        self.assertEqual(m.add_plan(2,1,"Чужая задача",None,2000),"missing")
        rows=m.plans_for(1,1)
        self.assertEqual(len(rows),3)
        self.assertEqual(m.plans_for(2,1),[])
        new=next(r for r in rows if r["source"]=="n")
        self.assertFalse(m.update_plan(2,"n",new["task_id"],"done"))
        self.assertTrue(m.update_plan(1,"n",new["task_id"],"done"))
        self.assertEqual(len(m.plans_for(1,1)),2)
        self.assertTrue(m.update_plan(1,"l",1,"done"))
        self.assertEqual(len(m.plans_for(1,1)),1)
        self.assertTrue(m.delete_car(1,1))
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM maintenance_tasks").fetchone()[0],0)

    async def test_multiple_reminders_first_condition_and_no_duplicates(self):
        bot=AsyncMock()
        self.assertEqual(m.add_plan(1,1,"Пробег сначала","2099-01-01",900),"added")
        self.assertEqual(m.add_plan(1,1,"Дата сначала","2000-01-01",300000),"added")
        self.assertEqual(m.add_plan(1,1,"Позже","2099-01-01",1000),"added")
        await m.notify_due(bot)
        await m.notify_due(bot)
        self.assertEqual(bot.send_message.await_count,2)
        self.assertTrue(all(call.args[0]==1 for call in bot.send_message.await_args_list))
        with m.db() as conn:
            conn.execute("UPDATE cars SET mileage='1000' WHERE id=1")
        await m.notify_due(bot)
        await m.notify_due(bot)
        self.assertEqual(bot.send_message.await_count,3)

    def test_plan_limit(self):
        for i in range(m.MAX_ACTIVE_PLANS):
            self.assertEqual(m.add_plan(1,1,f"ТО {i}",None,1000+i),"added")
        self.assertEqual(m.add_plan(1,1,"Последняя",None,2000),"full")

    def test_dtc_local_dictionary(self):
        self.assertEqual(m.dtc_codes("P0300, P0171 p0300 Р0301 P1999"),["P0300","P0171","P0301","P1999"])
        report=m.analyze_symptoms("P0300 P0420")
        self.assertIn("Коды OBD-II",report)
        self.assertIn("Пропуски воспламенения",report)
        self.assertIn("каталитической",report)
        unknown=m.dtc_report("P1999")
        self.assertIn("нет расшифровки",unknown)
        self.assertNotIn("P030",m.dtc_report("XP0300Z"))

    def test_targeted_optional_questions(self):
        questions=m.follow_up_questions("Скрип при торможении")
        self.assertIn("С какой стороны",questions[0])
        self.assertIn("вибрация",questions[1])
        self.assertEqual(m.follow_up_questions("Скрип при торможении спереди, вибрации нет"),[])
        self.assertTrue(any("холодном" in q for q in m.follow_up_questions("Стартер щелкает")))
        self.assertTrue(any("симптомы" in q for q in m.follow_up_questions("P0300")))
        self.assertIn("с похожего обращения",m.follow_up_questions("Скрип при торможении",previous=True)[0])
        self.assertEqual(m.follow_up_questions("Педаль тормоза провалилась",previous=True,service=True),[])

    def test_related_history_scoped_and_escaped(self):
        with m.db() as conn:
            conn.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(2,1,'Другой автомобиль','2026-01-01')")
            conn.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(3,2,'Чужой автомобиль','2026-01-01')")
            for uid,car_id,description in (
                (1,1,"Скрип тормозов <old>"),(1,1,"Гудит коробка"),
                (1,2,"Тормоза ДРУГАЯ_МАШИНА"),(2,3,"Тормоза ЧУЖОЙ_ПОЛЬЗОВАТЕЛЬ")
            ):
                conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at) VALUES(?,?,?,'2026-01-01')",
                             (uid,car_id,description))
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'Замена колодок <old>','2026-01-02')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,2,'Колодки ДРУГАЯ_МАШИНА','2026-01-03')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(2,3,'Тормоза ЧУЖОЙ_ПОЛЬЗОВАТЕЛЬ','2026-01-04')")
        matches, service=m.diagnostic_history(1,1,"Скрип при торможении")
        self.assertEqual(len(matches),1)
        self.assertIn("Замена колодок",service["title"])
        note=m.diagnostic_history_note(matches,service)
        self.assertIn("&lt;old&gt;",note)
        self.assertNotIn("ДРУГАЯ_МАШИНА",note)
        self.assertNotIn("ЧУЖОЙ_ПОЛЬЗОВАТЕЛЬ",note)
        self.assertEqual(m.diagnostic_history(2,1,"Скрип при торможении"),([],None))

    def test_related_codes_exact_match(self):
        with m.db() as conn:
            for description in ("Горит индикатор P0300","Горит индикатор P0420","Горит индикатор P0300 повторно"):
                conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at) VALUES(1,1,?,'2026-01-01')",(description,))
        matches,_=m.diagnostic_history(1,1,"Горит индикатор P0300")
        self.assertEqual(len(matches),2)
        self.assertTrue(all("P0300" in r["symptoms"] for r in matches))

    @patch.dict(os.environ, {"PLUS_STARS":"99","GROQ_API_KEY":""})
    async def test_follow_up_finish_uses_one_check(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        await state.set_state(m.Diagnosis.symptoms)
        await state.update_data(car_id=1)
        self.msg.text="Скрип при торможении"
        self.msg.caption=None
        await m.diagnosis_symptoms(self.msg,state)
        self.assertEqual(await state.get_state(),m.Diagnosis.media.state)
        self.assertIn("С какой стороны",self.msg.answer.await_args.args[0])
        self.assertEqual(self.msg.answer.await_args.kwargs["reply_markup"].keyboard[0][0].text,m.DIAG_FINISH)
        day=datetime.now(timezone.utc).date().isoformat()
        self.assertEqual(m.used(1,"text",day),0)
        self.msg.text="Спереди, вибрации нет"
        await m.diagnosis_invalid(self.msg,state)
        self.assertIn("Спереди, вибрации нет",(await state.get_data())["symptoms"])
        self.assertEqual(m.used(1,"text",day),0)
        self.msg.text=m.DIAG_FINISH
        with patch.object(m,"extract_media",return_value=None):
            await m.diagnosis_skip(self.msg,state,AsyncMock())
        self.assertEqual(m.used(1,"text",day),1)
        self.assertIsNone(await state.get_state())
        with m.db() as conn:
            row=conn.execute("SELECT symptoms,analysis FROM diagnostics").fetchone()
        self.assertIn("Скрип при торможении",row["symptoms"])
        self.assertIn("Спереди, вибрации нет",row["symptoms"])

    async def test_history_is_local_not_sent_to_model(self):
        with m.db() as conn:
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at) VALUES(1,1,'Скрип тормозов PRIVATE_PAST','2026-01-01')")
            conn.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'Колодки PRIVATE_SERVICE','2026-01-02')")
        state=AsyncMock()
        state.get_data.return_value={"car_id":1,"symptoms":"Скрип при торможении"}
        self.msg.caption=None
        with patch.object(m,"extract_media",return_value=None), patch.object(m,"analyze_with_groq",new_callable=AsyncMock) as model:
            model.return_value="Предварительная оценка"
            await m.save_diagnosis(self.msg,state,AsyncMock())
            self.assertEqual(model.await_args.args[0],"Скрип при торможении")
            self.assertNotIn("PRIVATE_PAST",str(model.await_args.args))
            self.assertNotIn("PRIVATE_SERVICE",str(model.await_args.args))
        with m.db() as conn:
            result=conn.execute("SELECT analysis FROM diagnostics ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn("PRIVATE_PAST",result)
        self.assertIn("PRIVATE_SERVICE",result)
        self.assertIn("не подтверждение поломки",result)

    @patch.dict(os.environ, {"PLUS_STARS":"99","GROQ_API_KEY":""})
    async def test_bonus_checks_consumed_only_after_normal_quota(self):
        day=datetime.now(timezone.utc).date().isoformat()
        with m.db() as conn:
            m.extras.account(conn,1)
            conn.execute("UPDATE referral_accounts SET balance=2 WHERE uid=1")
            conn.execute("INSERT INTO daily_usage VALUES(1,'text',?,2)",(day,))
        state=AsyncMock()
        state.get_data.return_value={"car_id":1,"symptoms":"шум на ходу"}
        self.msg.caption=None
        with patch.object(m,"extract_media",return_value=None):
            await m.save_diagnosis(self.msg,state,AsyncMock())
            self.assertEqual(m.bonus_balance(1),2)
            await m.save_diagnosis(self.msg,state,AsyncMock())
            self.assertEqual(m.bonus_balance(1),1)
            await m.save_diagnosis(self.msg,state,AsyncMock())
            self.assertEqual(m.bonus_balance(1),0)
            await m.save_diagnosis(self.msg,state,AsyncMock())
        self.assertEqual(m.used(1,"text",day),5)
        self.assertEqual(m.used(1,"sound",day),0)
        self.assertEqual(m.used(1,"photo",day),0)
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM diagnostics").fetchone()[0],3)

    @patch.dict(os.environ, {"PLUS_STARS":"99","GROQ_API_KEY":""})
    async def test_referral_earned_after_successful_diagnosis(self):
        with m.db() as conn:
            code=m.extras.account(conn,2)["code"]
            conn.execute("DELETE FROM visitors WHERE uid=1")
            self.assertTrue(m.extras.register_visitor(conn,1,"/start ref_"+code))
        self.assertEqual(m.bonus_balance(2),0)
        state=AsyncMock()
        state.get_data.return_value={"car_id":1,"symptoms":"Скрип тормозов"}
        self.msg.caption=None
        with patch.object(m,"extract_media",return_value=None):
            await m.save_diagnosis(self.msg,state,AsyncMock())
            await m.save_diagnosis(self.msg,state,AsyncMock())
        self.assertEqual(m.bonus_balance(2),m.extras.REWARD)
        self.assertEqual(m.bonus_balance(1),0)

    async def test_fuel_estimate_and_passport(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        await m.fuel_start(self.msg,state,1,1)
        self.msg.text="1100 30 1800 RUB полный"
        await m.fuel_save(self.msg,state)
        self.assertIn("1800",self.msg.answer.await_args.args[0].replace(" ",""))
        await m.fuel_start(self.msg,state,1,1)
        self.msg.text="1400 30 1900 RUB полный"
        await m.fuel_save(self.msg,state)
        self.assertIn("10,0 л/100",self.msg.answer.await_args.args[0])
        await m.show_passport(self.msg,1)
        self.assertIn("Заправок: 2",self.msg.answer.await_args.args[0])
        self.assertIn("3 700 ₽",self.msg.answer.await_args.args[0])
        await m.estimate_start(self.msg,state)
        self.msg.text="RUB 10000-14000 5000-7000"
        await m.estimate_save(self.msg,state)
        self.assertIn("15 000 ₽ — 21 000 ₽",self.msg.answer.await_args.args[0])
        self.assertIsNone(await state.get_state())

    async def test_private_workshop_report(self):
        with m.db() as conn:
            conn.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(2,1,'SECOND_CAR','2026-01-01')")
            conn.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(3,2,'OTHER_USER','2026-01-01')")
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,analysis,created_at,media_path) VALUES(1,1,'MY_SYMPTOM','<b>Result</b>','2026-01-01','PRIVATE_FILE_PATH')")
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at) VALUES(1,2,'SECOND_CAR_SYMPTOM','2026-01-01')")
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at) VALUES(2,3,'OTHER_USER_SYMPTOM','2026-01-01')")
            m.extras.set_feedback(conn,1,1,"fixed","MY_CONFIRMED_REPAIR")
        await m.workshop_report(self.msg,1)
        document=self.msg.answer_document.await_args.args[0]
        report=document.data.decode("utf-8")
        self.assertIn("MY_SYMPTOM",report)
        self.assertIn("MY_CONFIRMED_REPAIR",report)
        self.assertNotIn("SECOND_CAR_SYMPTOM",report)
        self.assertNotIn("OTHER_USER",report)
        self.assertNotIn("PRIVATE_FILE_PATH",report)
        self.assertNotIn("<b>",report)

    async def test_feedback_history_and_private_callback(self):
        with m.db() as conn:
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,created_at) VALUES(1,1,'Скрип тормозов','2026-01-01')")
            self.assertTrue(m.extras.set_feedback(conn,1,1,"fixed","Заменили колодки <private>"))
        rows,service=m.diagnostic_history(1,1,"Скрип при торможении")
        note=m.diagnostic_history_note(rows,service)
        self.assertIn("Устранено",note)
        self.assertIn("&lt;private&gt;",note)
        self.msg.chat.id=self.msg.from_user.id=2
        cb=SimpleNamespace(message=self.msg,from_user=self.msg.from_user,data="x:fbset:1:unfixed",answer=AsyncMock())
        await m.extra_callback(cb,AsyncMock(),AsyncMock())
        with m.db() as conn:
            self.assertEqual(m.extras.feedback(conn,1,1)["outcome"],"fixed")
        self.assertIn("не найдено",self.msg.answer.await_args.args[0])

    @patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":"12","SUPPORT_AGENT_IDS":"21"})
    async def test_broadcast_owner_only_and_confirmation(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        m.init_db()
        bot=AsyncMock()
        self.msg.chat.id=self.msg.from_user.id=21
        cb=SimpleNamespace(message=self.msg,from_user=self.msg.from_user,data="x:bcast:new",answer=AsyncMock())
        await m.extra_callback(cb,AsyncMock(),bot)
        cb.answer.assert_awaited_once_with("Доступ закрыт.",show_alert=True)
        cb.data="adm:broadcast"
        await m.admin_action(cb,AsyncMock(),bot)
        self.assertEqual(self.msg.answer.await_args.args[0],"Доступ закрыт.")
        self.msg.chat.id=self.msg.from_user.id=12
        with m.db() as conn:
            m.extras.opt_news(conn,1,True)
            m.extras.opt_news(conn,2,False)
        state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=12,user_id=12))
        cb.data="x:bcast:new"
        await m.extra_callback(cb,state,bot)
        self.msg.text="Новости <test>"
        await m.broadcast_draft(self.msg,state)
        bot.send_message.assert_not_awaited()
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0],0)
        nonce=(await state.get_data())["nonce"]
        cb.data="x:bcast:send:"+nonce
        await m.extra_callback(cb,state,bot)
        await m.extra_callback(cb,state,bot)
        with m.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0],1)
        await m.broadcast_step(bot)
        await m.broadcast_step(bot)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0],1)
        self.assertIn("Новости <test>",bot.send_message.await_args.args[1])
        self.assertIsNone(bot.send_message.await_args.kwargs["parse_mode"])

    async def test_road_help_and_referral_link(self):
        await m.road_help(self.msg,"road:tow")
        self.assertIn("не вызывает эвакуатор самостоятельно",self.msg.answer.await_args.args[0])
        bot=AsyncMock()
        bot.get_me.return_value=SimpleNamespace(username="DemoBot")
        await m.show_referral(self.msg,1,bot)
        self.assertIn("https://t.me/DemoBot?start=ref_",self.msg.answer.await_args.args[0])

    def test_sound_frequency_ranges(self):
        x=np.sin(np.arange(48000)*2*np.pi*1200/16000)*.3
        result=media.measure(x)
        self.assertIn("1200 Гц",result)
        self.assertIn("300–1500 Гц",result)
        self.assertIn("Источник звука",result)
        var=x.copy(); var[:16000]*=.1
        self.assertIn("Уровень звука заметно меняется",media.measure(var))

    async def test_add_symptoms_before_media(self):
        from aiogram.fsm.storage.memory import MemoryStorage
        from aiogram.fsm.storage.base import StorageKey
        state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        await state.set_state(m.Diagnosis.media)
        await state.update_data(car_id=1,mode=m.BTN_SOUND,symptoms="Шум при запуске")
        self.msg.text="Громче на холодную"
        await m.diagnosis_invalid(self.msg,state)
        self.assertIn("Громче на холодную",(await state.get_data())["symptoms"])
        self.assertIn("Шум при запуске",(await state.get_data())["symptoms"])
        self.assertEqual(await state.get_state(),m.Diagnosis.media.state)

    async def test_direct_media_transitions(self):
        state=AsyncMock()
        bot=AsyncMock()
        with patch.object(m,"save_diagnosis",new_callable=AsyncMock) as save:
            await m.diagnosis_direct_media(self.msg,state,bot)
            state.set_state.assert_awaited_once_with(m.Diagnosis.media)
            save.assert_awaited_once_with(self.msg,state,bot)


if __name__ == "__main__":
    unittest.main()
