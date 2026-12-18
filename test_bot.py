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
        admin = patch.dict(os.environ, {"ADMIN_TELEGRAM_ID":""})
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
        self.assertEqual({b.text for row in m.main_keyboard().keyboard for b in row}, m.MENU_BUTTONS - {m.BTN_CANCEL, "⭐ Плюс"})


if __name__ == "__main__":
    unittest.main()
