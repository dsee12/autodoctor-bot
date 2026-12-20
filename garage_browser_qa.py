"""Optional local mobile UI smoke test (requires Playwright + Chromium).
Synthetic SQLite and Telegram HMAC only; never launches a live bot.
"""
import asyncio
import json
import os
import tempfile
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from aiohttp import web
from playwright.async_api import async_playwright,expect
import main as m
import miniapp as w
from test_pro_next import TOKEN,signed

async def run():
    with tempfile.TemporaryDirectory() as temp,patch.object(m,'DB_PATH',Path(temp)/'demo.db'),patch.dict(os.environ,{'PLUS_STARS':'','ADMIN_TELEGRAM_ID':'','SUPPORT_AGENT_IDS':''}):
        m.init_db();today=datetime.now(timezone.utc).date().isoformat()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,engine,mileage,created_at) VALUES(1,1,'Моя машина','ВАЗ','2114','2012','1.6 бензин','125000',?)",(today,))
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,engine,mileage,created_at) VALUES(2,1,'Вторая машина','Kia','Rio','2020','1.6','63400',?)",(today,))
            m._save_selected(c,1,1)
            c.execute("INSERT INTO service_records(user_id,car_id,title,details,date,mileage,cost_minor,currency) VALUES(1,1,'Замена масла','Фильтр и масло',?,'124000',450000,'RUB')",(today,))
            c.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,analysis,created_at) VALUES(1,1,'Свист при холодном запуске','Проверить ремень в сервисе.',?)",(today,))
            c.execute("INSERT INTO maintenance_tasks(car_id,title,km,created_at) VALUES(1,'Замена воздушного фильтра',125000,?)",(today,))
        app=w.make_app(TOKEN,m.db,lambda uid:m.allowance(uid,'cars'));runner=web.AppRunner(app,access_log=None)
        await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start();port=site._server.sockets[0].getsockname()[1]
        try:
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH','/usr/bin/chromium'),headless=True,args=['--no-sandbox'])
                async def start_page(uid,width):
                    page=await browser.new_page(viewport={'width':width,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True)
                    errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.on('console',lambda msg:errors.append(msg.text) if msg.type=='error' and 'Refused' in msg.text else None)
                    js='window.Telegram={WebApp:{initData:'+json.dumps(signed(uid))+',ready(){},expand(){},setHeaderColor(){},setBackgroundColor(){},close(){},openTelegramLink(url){window.testChatUrl=url}}};'
                    await page.route('https://telegram.org/js/telegram-web-app.js',lambda route:route.fulfill(status=200,content_type='text/javascript',body=js))
                    await page.goto(f'http://127.0.0.1:{port}/app');await page.locator('#loading').wait_for(state='hidden')
                    return page,errors
                page,errs=await start_page(1,390);await page.locator('#workspace').wait_for();assert '2114' in await page.locator('#car-select').inner_text()
                assert '125' in await page.locator('#odometer').inner_text()
                if os.getenv('GARAGE_PREVIEW_DIR'):
                    root=Path(os.environ['GARAGE_PREVIEW_DIR']);root.mkdir(exist_ok=True,parents=True);await page.screenshot(path=str(root/'garage.png'))
                async def tab(name):await page.locator('#nav-'+name).click();await page.locator('#tab-'+name).wait_for()
                async def save():await page.locator('#submit').click();await page.locator('#edit-dialog').wait_for(state='hidden')
                await tab('diagnosis');await page.get_by_role('button',name='Анализ звука',exact=False).click();assert (await page.evaluate('window.testChatUrl')).endswith('garage_sound')
                if os.getenv('GARAGE_PREVIEW_DIR'):await page.screenshot(path=str(root/'diagnosis.png'))
                await tab('costs');assert await page.locator('#cost-chart .chart-row').count()==6;assert await page.locator('.service-bar').last.evaluate('(e)=>e.getBoundingClientRect().width>0')
                await page.get_by_role('button',name='+ Заправка',exact=True).click();await page.locator('input[name=mileage]').fill('125100');await page.locator('input[name=liters]').fill('42,5');await page.locator('input[name=amount]').fill('2500');await save()
                await tab('history');await page.locator('#history-filter').select_option('fuel');assert await page.locator('#history-list .list-row').count()==1
                await page.locator('#history-filter').select_option('all');await page.locator('#history-search').fill('масла');assert await page.locator('#history-list .list-row').count()==1;await page.locator('#history-search').fill('')
                await tab('maintenance');assert 'Срок наступил' in await page.locator('#plan-list').inner_text();await page.get_by_role('button',name='Отметить выполненным').click();await save();assert 'Запланируй' in await page.locator('#plan-list').inner_text()
                await tab('garage');await page.get_by_role('button',name='Изменить',exact=True).click();await expect(page.locator('#model-options option[value="2114"]')).to_have_count(1);await page.locator('input[name=engine]').fill('1.6 8V');await save();assert '8V' in await page.locator('#car-metadata').inner_text()
                await page.locator('#car-select').select_option('2');await expect(page.locator('#odometer')).to_contain_text('63')
                await page.get_by_role('button',name='Добавить автомобиль').click();await page.locator('input[name=name]').fill('Третья машина');await page.locator('input[name=make]').fill('Toyota');await page.locator('input[name=model]').fill('Corolla');await save();assert 'Corolla' in await page.locator('#car-select').inner_text()
                await page.reload();await page.locator('#workspace').wait_for();assert 'Corolla' in await page.locator('#car-select').locator('option:checked').inner_text()
                assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth');assert not errs,errs
                for width in (320,375,430,768):
                    p,errors=await start_page(1,width);await p.locator('#workspace').wait_for();assert await p.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),width
                    assert not errors,errors;await p.close()
                empty,errors=await start_page(42,320);await empty.locator('#no-cars').wait_for();await empty.get_by_role('button',name='Добавить автомобиль').click();await empty.locator('input[name=name]').fill('Первый автомобиль');await empty.locator('#submit').click();await empty.locator('#workspace').wait_for();assert not errors,errors
                await browser.close()
        finally:await runner.cleanup()
    print('Mobile browser QA PASS: widths 320/375/390/430/768; real API; fuel, history search, plan completion, edit, add, select, persistence, no-car and deep links.')
if __name__=='__main__':asyncio.run(run())
