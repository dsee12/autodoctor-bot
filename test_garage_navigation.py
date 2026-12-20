"""Telegram menu setup and chat transitions, entirely mocked: no production token."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from aiogram.types import MenuButtonCommands, MenuButtonWebApp, WebAppInfo
import main as m

ORIGIN = 'https://autodoctor-garage.dagenmag.workers.dev'
URL = ORIGIN + '/app'

class MenuButtonTests(unittest.IsolatedAsyncioTestCase):
    async def test_publish_menu_for_all_chats(self):
        bot=SimpleNamespace(get_chat_menu_button=AsyncMock(return_value=MenuButtonCommands()),set_chat_menu_button=AsyncMock(return_value=True))
        with patch.dict(os.environ, {'AUTODOCTOR_MINIAPP_URL':ORIGIN}):
            self.assertTrue(await m.configure_garage_menu(bot,URL))
        bot.get_chat_menu_button.assert_awaited_once_with()
        button=bot.set_chat_menu_button.await_args.kwargs['menu_button']
        self.assertIsInstance(button,MenuButtonWebApp)
        self.assertEqual(button.text,'Гараж');self.assertEqual(button.web_app.url,URL)
        self.assertNotIn('chat_id',bot.set_chat_menu_button.await_args.kwargs)

    async def test_existing_shortcut_needs_no_write(self):
        bot=SimpleNamespace(get_chat_menu_button=AsyncMock(return_value=MenuButtonWebApp(text='Гараж',web_app=WebAppInfo(url=URL))),set_chat_menu_button=AsyncMock())
        with patch.dict(os.environ, {'AUTODOCTOR_MINIAPP_URL':ORIGIN}):
            self.assertTrue(await m.configure_garage_menu(bot,URL))
        bot.set_chat_menu_button.assert_not_awaited()

    async def test_unconfigured_and_wrong_origin_do_not_change_menu(self):
        bot=SimpleNamespace(get_chat_menu_button=AsyncMock(),set_chat_menu_button=AsyncMock())
        with patch.dict(os.environ, {'AUTODOCTOR_MINIAPP_URL':ORIGIN}):
            self.assertFalse(await m.configure_garage_menu(bot,''))
            self.assertFalse(await m.configure_garage_menu(bot,'https://invalid.example/app'))
        bot.get_chat_menu_button.assert_not_awaited();bot.set_chat_menu_button.assert_not_awaited()

    async def test_telegram_failure_is_nonfatal(self):
        bot=SimpleNamespace(get_chat_menu_button=AsyncMock(side_effect=RuntimeError('test error')),set_chat_menu_button=AsyncMock())
        with patch.dict(os.environ, {'AUTODOCTOR_MINIAPP_URL':ORIGIN}):
            self.assertFalse(await m.configure_garage_menu(bot,URL))
        bot.set_chat_menu_button.assert_not_awaited()

    async def test_full_history_deep_link_uses_authenticated_sender(self):
        message=SimpleNamespace(text='/start garage_history',chat=SimpleNamespace(type='private',id=42),from_user=SimpleNamespace(id=42),answer=AsyncMock())
        state=SimpleNamespace(clear=AsyncMock())
        with patch.object(m,'show_history',new_callable=AsyncMock) as history:
            await m.cmd_start(message,state)
            history.assert_awaited_once_with(message,42)
        state.clear.assert_awaited_once();message.answer.assert_not_awaited()
