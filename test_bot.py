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
        m.init_db()
        m.init_db()
        with m.db() as conn:
            conn.execute("INSERT INTO cars(user_id,name,mileage,created_at) VALUES(1,'Car','999','test')")
            m._save_selected(conn, 1, 1)
        self.msg = SimpleNamespace(from_user=SimpleNamespace(id=1), chat=SimpleNamespace(id=1),
                                   date=datetime.now(timezone.utc), answer=AsyncMock(),
                                   answer_document=AsyncMock())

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

    async def test_checkout(self):
        with patch.dict(os.environ, {"PLUS_STARS":"50","PLUS_SUPPORT":"test"}):
            q = SimpleNamespace(from_user=self.msg.from_user, currency="XTR", total_amount=50,
                                invoice_payload="plus30:2:50", answer=AsyncMock())
            await m.checkout(q)
            self.assertFalse(q.answer.await_args.kwargs["ok"])
            q.invoice_payload = "plus30:1:50"
            await m.checkout(q)
            self.assertTrue(q.answer.await_args.kwargs["ok"])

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
        self.assertEqual({b.text for row in m.main_keyboard().keyboard for b in row}, m.MENU_BUTTONS)


if __name__ == "__main__":
    unittest.main()
