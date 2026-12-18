import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, MagicMock, patch
from PIL import Image
import main
import media_analysis


class BotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(main, "DB_PATH", self.root / "bot.db"))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        main.init_db()
        with main.db() as conn:
            conn.executemany(
                "INSERT INTO cars(user_id,name,mileage,created_at) VALUES(?,?,?,?)",
                [(7, "Ford", 100, "today"), (8, "Other", 200, "today")],
            )
        main.init_db()
        self.bot = AsyncMock()
        self.message = Obj(from_user=Obj(id=7), answer=AsyncMock(), text="500")
        self.state = AsyncMock()
        self.state.get_data.return_value = {"car_id": 1}

    async def test_mileage(self):
        await main.set_reminder(self.message, self.state)
        await main.notify_due(self.bot)
        self.bot.send_message.assert_not_called()
        with main.db() as conn:
            conn.execute("UPDATE cars SET mileage='500' WHERE id=1")
        await main.notify_due(self.bot)
        await main.notify_due(self.bot)
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.bot.send_message.await_args.args[0], 7)

    async def test_date_retry(self):
        self.message.text = main.datetime.now(main.timezone.utc).strftime("%d.%m.%Y")
        await main.set_reminder(self.message, self.state)
        self.bot.send_message.side_effect = [TimeoutError(), None]
        await main.notify_due(self.bot)
        await main.notify_due(self.bot)
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_delete(self):
        await main.set_reminder(self.message, self.state)
        self.assertFalse(main.delete_car(8, 1))
        self.assertTrue(main.delete_car(7, 1))
        with main.db() as conn:
            self.assertFalse(conn.execute("SELECT * FROM reminders").fetchall())

    async def test_payment(self):
        order = Obj(
            currency="XTR",
            total_amount=20,
            invoice_payload="pro30:7:20",
            telegram_payment_charge_id="one",
        )
        self.assertEqual(main.price(), 0)
        self.assertFalse(main.valid_order(8, order, 20))
        self.assertFalse(main.valid_order(7, order, 21))
        await main.report(self.message, self.bot)
        self.bot.send_document.assert_not_called()
        main.grant(7, order)
        until = main.pro_until(7)
        main.grant(7, order)
        self.assertEqual(main.pro_until(7), until)
        order.telegram_payment_charge_id = "two"
        main.grant(7, order)
        self.assertEqual(main.pro_until(7), until + 30 * 86400)
        self.assertEqual(main.pro_until(8), 0)
        await main.report(self.message, self.bot)
        data = self.bot.send_document.await_args.args[1].data.decode()
        self.assertIn("Ford", data)
        self.assertNotIn("Other", data)

    async def test_urgent(self):
        self.message.text = "отказали тормоза"
        self.message.bot = self.bot
        self.message.audio = self.message.voice = self.message.video = (
            self.message.video_note
        ) = self.message.photo = self.message.document = None
        self.state.get_data.return_value["symptoms"] = self.message.text
        with patch.object(main, "analyze_with_groq") as api:
            await main.diagnosis_symptoms(self.message, self.state)
            api.assert_not_called()
        self.assertIn("🚨", self.message.answer.await_args.args[0])

    async def test_audio_and_image(self):
        os.environ.update(
            OPENAI_API_KEY="test",
            AUDIO_SERVICE_URL="https://example.invalid",
            AUDIO_SERVICE_TOKEN="test",
        )
        image = self.root / "test.jpg"
        Image.new("RGB", (25, 25)).save(image)
        audio = self.root / "test.wav"
        audio.write_bytes(b"test")
        with patch("media_analysis.aiohttp.ClientSession") as session:
            client = MagicMock()
            session.return_value.__aenter__.return_value = client
            response = client.post.return_value.__aenter__.return_value
            response.raise_for_status = MagicMock()
            response.json = AsyncMock(
                side_effect=[
                    {"choices": [{"message": {"content": "индикатор"}}]},
                    {"predictions": [{"label": "knock", "score": 0.85}]},
                ]
            )
            self.assertIn(
                "индикатор", await media_analysis.inspect_media(image, "панель")
            )
            self.assertIn("85%", await media_analysis.inspect_media(audio, "стук"))

    async def test_missing_providers(self):
        self.assertIn(
            "не подключён", await media_analysis.inspect_media("test.jpg", "")
        )
        self.assertIn(
            "не подключён", await media_analysis.inspect_media("test.wav", "")
        )
        self.assertIsNone(await main.analyze_with_groq("стук", main.selected_car(7)))

    async def test_long_html(self):
        await main.send_long(self.message, "<b>ТО</b>\n" + "&amp;" * 4200)
        self.assertEqual(self.message.answer.await_count, 2)
        self.assertEqual(
            "".join(c.args[0] for c in self.message.answer.await_args_list),
            "ТО\n" + "&" * 4200,
        )

    async def test_telegram_flow(self):
        from aiogram import Bot, Dispatcher
        from aiogram.types import Update
        from copy import deepcopy

        bot = Bot("123456:local-test")
        dp = Dispatcher()
        # Use a separate router so test runs do not mutate the production dispatcher.
        dp.include_router(deepcopy(main.router))
        with patch.object(bot.session, "make_request", new_callable=AsyncMock) as send:
            for i, txt in enumerate(
                [
                    "/start",
                    main.BTN_REMIND,
                    main.BTN_CANCEL,
                    main.BTN_DIAG,
                    "стучит на кочках",
                    "Пропустить",
                    main.BTN_HISTORY,
                ]
            ):
                event = Update.model_validate(
                    {
                        "update_id": i,
                        "message": {
                            "message_id": i,
                            "date": 1,
                            "chat": {"id": 7, "type": "private"},
                            "from": {"id": 7, "first_name": "Test", "is_bot": False},
                            "text": txt,
                        },
                    },
                    context={"bot": bot},
                )
                await dp.feed_update(bot, event)
            replies = [call.args[1].text for call in send.await_args_list]
            self.assertIn("отменено", replies[2])
            self.assertIn("стучит на кочках", replies[-1])
        await bot.session.close()

    async def test_checkout(self):
        query = Obj(
            currency="XTR",
            total_amount=50,
            invoice_payload="pro30:7:50",
            from_user=Obj(id=7),
            answer=AsyncMock(),
        )
        await main.check_order(query)
        self.assertFalse(query.answer.await_args.kwargs["ok"])
        os.environ.update(PRO_STARS="50", PAY_SUPPORT="@support")
        await main.check_order(query)
        query.answer.assert_awaited_with(ok=True)
