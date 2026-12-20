"""Local full Mini App walkthrough. No live bot or external analysis service."""
import asyncio,io,json,os,tempfile
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch,AsyncMock
from aiohttp import web
from playwright.async_api import async_playwright,expect
from PIL import Image
import main as m
import miniapp as w
import garage_tools as g
from test_pro_next import TOKEN,signed

async def run():
    with tempfile.TemporaryDirectory() as temp,patch.object(m,'DB_PATH',Path(temp)/'demo.db'),patch.dict(os.environ,{'PLUS_STARS':'','ADMIN_TELEGRAM_ID':'','SUPPORT_AGENT_IDS':''}),patch.object(m,'analyze_with_groq',new_callable=AsyncMock,return_value=None):
        m.init_db();today=datetime.now(timezone.utc).date().isoformat()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,engine,mileage,created_at) VALUES(1,1,'Моя машина','ВАЗ','2114','2012','1.6 бензин','125000',?)",(today,));m._save_selected(c,1,1)
            c.execute("INSERT INTO service_records(user_id,car_id,title,details,date,mileage,cost_minor,currency) VALUES(1,1,'Замена масла','Фильтр и масло',?,'124000',450000,'RUB')",(today,))
        engine=g.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,m.build_diagnosis_analysis,asyncio.Semaphore(1))
        app=w.make_app(TOKEN,m.db,lambda uid:m.allowance(uid,'cars'),engine);runner=web.AppRunner(app,access_log=None)
        await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start();port=site._server.sockets[0].getsockname()[1]
        try:
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH','/usr/bin/chromium'),headless=True,args=['--no-sandbox'])
                async def start(width):
                    page=await browser.new_page(viewport={'width':width,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True,accept_downloads=True)
                    errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.on('console',lambda msg:errors.append(msg.text) if msg.type=='error' and 'Refused' in msg.text else None)
                    js='window.Telegram={WebApp:{initData:'+json.dumps(signed(1))+',ready(){},expand(){},setHeaderColor(){},setBackgroundColor(){},close(){},openTelegramLink(url){window.testChatUrl=url}}};'
                    await page.route('https://telegram.org/js/telegram-web-app.js',lambda route:route.fulfill(status=200,content_type='text/javascript',body=js));await page.goto(f'http://127.0.0.1:{port}/app');await page.locator('#workspace').wait_for();return page,errors
                page,errs=await start(390);await page.locator('#nav-diagnosis').click();await page.get_by_role('button',name='Описание проблемы',exact=False).click();await page.locator('#tool-dialog textarea').fill('Машина не заводится');await page.get_by_role('button',name='Начать проверку').click();await page.get_by_role('button',name='Частые щелчки при запуске').click();await page.get_by_role('button',name='Подсветка заметно тускнела').click();await expect(page.locator('#tool-body')).to_contain_text('Предварительный результат',timeout=15000);await expect(page.locator('#tool-body')).to_contain_text('Сохранено в истории');await page.get_by_role('button',name='Готово').click();await page.locator('#refresh').wait_for();await expect(page.locator('#refresh')).to_be_enabled()
                await page.get_by_role('button',name='Индикаторы',exact=False).click();await expect(page.locator('#tool-body')).to_contain_text('Маслёнка');await page.locator('#tool-close').click()
                await page.get_by_role('button',name='Узлы автомобиля',exact=False).click();await page.get_by_role('button',name='Тормоза',exact=True).click();await expect(page.locator('.system-advice')).to_contain_text('торможении');await page.locator('#tool-close').click()
                await page.get_by_role('button',name='Запчасти',exact=False).click();await page.locator('#tool-dialog input').fill('масляный фильтр');await page.get_by_role('button',name='Подготовить поиск').click();await expect(page.locator('.part-query')).to_contain_text('ВАЗ 2114');assert 'yandex.ru/search/' in await page.get_by_role('link',name='Искать в Яндексе').get_attribute('href');await page.locator('#tool-close').click()
                await page.locator('#nav-costs').click();await page.get_by_role('button',name='Калькулятор ремонта',exact=False).click();fields=page.locator('#tool-dialog input');await fields.nth(0).fill('1000');await fields.nth(1).fill('2000');await fields.nth(2).fill('500');await fields.nth(3).fill('700');await page.get_by_role('button',name='Рассчитать').click();await expect(page.locator('.tool-total')).to_contain_text('1');await page.locator('#tool-close').click()
                await page.locator('#nav-history').click();await page.get_by_role('button',name='Весь журнал и расширенный поиск').click();await expect(page.locator('#tool-body')).to_contain_text('Замена масла')
                await page.get_by_placeholder('Например, замена масла или 20.12.2026').fill('МАСЛА');await page.get_by_role('button',name='Найти',exact=True).click();await expect(page.locator('#tool-body')).to_contain_text('Показано записей: 1');await expect(page.locator('#tool-body')).to_contain_text('Замена масла');await page.locator('#tool-close').click()
                await page.get_by_role('button',name='Сервисная книжка',exact=True).click();await expect(page.locator('.book-list')).to_contain_text('Замена масла');await page.get_by_role('button',name='Отчёт для мастера PDF').click();await page.get_by_role('button',name='Сформировать PDF').click();await page.get_by_role('link',name='Скачать AutoDoctor_report.pdf').wait_for()
                async with page.expect_download() as downloading:await page.get_by_role('link',name='Скачать AutoDoctor_report.pdf').click()
                download=await downloading.value;pdf=Path(await download.path()).read_bytes();assert pdf.startswith(b'%PDF');await page.locator('#tool-close').click()
                await page.locator('#nav-garage').click();await page.get_by_role('button',name='Фото авто',exact=True).click();await expect(page.locator('#tool-close')).to_be_enabled();buf=io.BytesIO();Image.new('RGB',(800,600),(145,170,155)).save(buf,'JPEG');await page.locator('#tool-dialog input[type=file]').set_input_files({'name':'test.jpg','mimeType':'image/jpeg','buffer':buf.getvalue()});await page.get_by_role('button',name='Сохранить фото').click();await expect(page.locator('#tool-body')).to_contain_text('Фото сохранено');await page.locator('#tool-close').click();await page.locator('#car-photo').wait_for();await page.locator('#theme').click();await expect(page.locator('html')).to_have_attribute('data-theme','light');assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth');assert not errs,errs
                if os.getenv('GARAGE_PREVIEW_DIR'):
                    root=Path(os.environ['GARAGE_PREVIEW_DIR']);root.mkdir(parents=True,exist_ok=True);await page.locator('#nav-diagnosis').click();await page.screenshot(path=str(root/'light.png'));await page.locator('#theme').click();await page.screenshot(path=str(root/'dark.png'));await page.get_by_role('button',name='Узлы автомобиля',exact=False).click();await page.screenshot(path=str(root/'systems.png'))
                for width in (320,375,430,768):
                    p,errors=await start(width);await p.locator('#nav-diagnosis').click();assert await p.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),width;await p.get_by_role('button',name='Узлы автомобиля',exact=False).click();assert await p.evaluate('document.querySelector("#tool-dialog").scrollWidth <= document.querySelector("#tool-dialog").clientWidth'),width;assert not errors,errors;await p.close()
                await browser.close()
        finally:await runner.cleanup()
    print('MAX mobile QA PASS: adaptive diagnosis, history, PDF download, vehicle photo, light/dark, systems, indicators, estimate, parts; 5 widths.')
if __name__=='__main__':asyncio.run(run())
