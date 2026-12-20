"""Browser navigation QA: real HTML/CSS/JS, synthetic Telegram bridge and API.
No Telegram credentials, no production data, no calls to external services.
For authenticated backend integration run the existing garage_max_browser_qa.py.
"""
import asyncio, json, os
from pathlib import Path
from aiohttp import web
from playwright.async_api import async_playwright, expect

ROOT=Path(__file__).parent/'webapp'
BRIDGE='''window.qa={links:[],backVisible:false,callbacks:{},closeCount:0,events:[]};window.Telegram={WebApp:{initData:'synthetic-nav-qa',version:'8.0',ready(){},expand(){},setHeaderColor(){},setBackgroundColor(){},setBottomBarColor(){},isVersionAtLeast(){return true},enableClosingConfirmation(){},disableClosingConfirmation(){},showConfirm(message,callback){qa.lastConfirm=message;qa.confirmAnswer=callback},onEvent(n,f){window.qa.callbacks[n]=f},BackButton:{onClick(f){window.qa.back=f},show(){window.qa.backVisible=true},hide(){window.qa.backVisible=false}},openTelegramLink(url){window.qa.links.push(url);qa.events.push('link')},close(){window.qa.closeCount++;qa.events.push('close')},HapticFeedback:{impactOccurred(){},notificationOccurred(){}}}};'''
CAR={'id':1,'name':'Моя машина','make':'ВАЗ','model':'2114','year':'2012','engine':'1.6 бензин','mileage':125000,'hasPhoto':False}
ROW={'id':1,'kind':'diag','title':'Проверка двигателя','detail':'Синтетическая запись','date':'2026-12-20','mileage':125000,'amount':None,'currency':None}

def view(history=None,available=True):
 return {'cars':[CAR],'selected':1,'today':'2026-12-20','carLimit':10,'diagnosticEnabled':available,'plans':[], 'history':history or [],'stats':{'diagCount':len(history or []),'serviceCount':1,'fuelCount':1,'consumption':None,'costs':{},'fuelCycles':[],'mileage':[]}}

async def run():
 calls=[];history=[];failures={'lights':1};available=True;
 async def api(req):
  b=await req.json();assert b['initData']=='synthetic-nav-qa';action=b['action'];calls.append(action)
  if failures.get(action,0):failures[action]-=1;return web.json_response({'error':'Сервер временно недоступен'},status=503)
  if action=='lights':return web.json_response({'lights':[{'title':'Маслёнка','advice':'Остановись безопасно.'}]})
  if action=='history_page':
   assert b['car']==1
   if b['query']=='старое':return web.json_response({'records':[dict(ROW,title='Старое обслуживание')],'next':None})
   if b['cursor']:return web.json_response({'records':[dict(ROW,title='Запись со следующей страницы')],'next':None})
   return web.json_response({'records':[ROW],'next':['2026-12-20','diag',1]})
  if action=='book':return web.json_response({'records':[{'title':'Замена масла','date':'2026-12-20','detail':'Фильтр','mileage':124000}], 'next':None})
  if action=='guide':return web.json_response({'critical':True,'first':'Не продолжай движение.'} if b.get('symptoms')=='Потерял тормоза' else {'critical':False})
  if action=='limits':return web.json_response({'limits':{'text':2,'photo':1,'sound':1},'bonus':0})
  return web.json_response(view(history,available))
 async def upload(req):
  assert req.headers['X-Telegram-Init-Data']=='synthetic-nav-qa';calls.append('upload');history.append(ROW)
  return web.json_response({'saved':True,'critical':False,'analysis':'Синтетический ответ','limits':{'text':1}})
 async def asset(req):
  name=req.match_info.get('name') or 'index.html';assert name in {'index.html','app.js','tools.js','style.css','catalog.json'}
  response=web.FileResponse(ROOT/name);response.headers['Cache-Control']='no-store';return response
 app=web.Application();app.router.add_post('/app/api',api);app.router.add_post('/app/upload',upload);app.router.add_get('/app',asset);app.router.add_get('/app/{name}',asset)
 runner=web.AppRunner(app,access_log=None);await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start();port=site._server.sockets[0].getsockname()[1];url=f'http://127.0.0.1:{port}/app'
 try:
  async with async_playwright() as pw:
   browser=await pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH','/usr/bin/chromium'),headless=True,args=['--no-sandbox'])
   async def start(width,bridge=BRIDGE):
    p=await browser.new_page(viewport={'width':width,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True)
    errors=[];p.on('pageerror',lambda e:errors.append(str(e)));await p.route('https://telegram.org/js/telegram-web-app.js',lambda route:route.fulfill(status=200,content_type='text/javascript',body=bridge));await p.goto(url);await expect(p.locator('#workspace')).to_be_visible();return p,errors
   p,errors=await start(390)
   # Quick action and Telegram native back.
   await p.get_by_role('button',name='Начать диагностику').click();await expect(p.locator('#nav-diagnosis')).to_have_attribute('aria-selected','true');assert await p.evaluate('qa.backVisible');await p.evaluate('qa.back()');await expect(p.locator('#nav-garage')).to_have_attribute('aria-selected','true');assert not await p.evaluate('qa.backVisible')
   # Full five-tab history, then reverse to root.
   for name in ('diagnosis','costs','history','maintenance'):await p.locator('#nav-'+name).click();await expect(p.locator('#tab-'+name)).to_be_visible()
   for name in ('history','costs','diagnosis','garage'):await p.evaluate('qa.back()');await expect(p.locator('#nav-'+name)).to_have_attribute('aria-selected','true')
   # Nested dialogs retain the previous chosen system and return to it.
   await p.locator('#nav-diagnosis').click();await p.get_by_role('button',name='Узлы автомобиля',exact=False).click();await p.get_by_role('button',name='Тормоза',exact=True).click();await p.get_by_role('button',name='Описать проблему').click();await expect(p.locator('#tool-title')).to_have_text('Диагностика по симптомам');await p.evaluate('qa.back()');await expect(p.locator('#tool-title')).to_have_text('Узлы автомобиля');await expect(p.get_by_role('button',name='Тормоза',exact=True)).to_have_attribute('aria-pressed','true');await p.evaluate('qa.back()');await expect(p.locator('#tool-dialog')).not_to_be_visible()
   # Failed READ is retryable without closing the assistant.
   await p.get_by_role('button',name='С чего начать',exact=False).click();await p.get_by_role('button',name='Выбрать значок вручную').click();await expect(p.locator('#tool-retry')).to_be_visible();await p.locator('#tool-retry').click();await expect(p.locator('#tool-body')).to_contain_text('Маслёнка');await p.locator('#tool-back').click();await expect(p.locator('#tool-title')).to_have_text('Помощник водителя');await p.locator('#tool-close').click()
   # Emergency advice does not upload data or leave the app.
   await p.get_by_role('button',name='Описание проблемы',exact=False).click();await p.locator('#tool-dialog textarea').fill('Потерял тормоза');await p.get_by_role('button',name='Начать проверку').click()
   await expect(p.locator('#tool-body')).to_contain_text('Лимит не списан');assert calls.count('upload')==0;assert await p.evaluate('qa.events.length')==0
   await p.get_by_role('button',name='Закрыть проверку').click();await expect(p.locator('#tool-dialog')).not_to_be_visible()
   # Successful diagnosis jumps to the actual refreshed history.
   await p.get_by_role('button',name='Описание проблемы',exact=False).click();await p.locator('#tool-dialog textarea').fill('Синтетический симптом');await p.get_by_role('button',name='Начать проверку').click();await p.get_by_role('button',name='Посмотреть в истории').click();await expect(p.locator('#nav-history')).to_have_attribute('aria-selected','true');await expect(p.locator('#history-list')).to_contain_text('Проверка двигателя');assert calls.count('upload')==1
   assert await p.evaluate('qa.links.length')==0;assert await p.evaluate('qa.closeCount')==0
   # Full journal stays in the Mini App, searches old records, and pages.
   await p.get_by_role('button',name='Весь журнал и расширенный поиск').click();await expect(p.locator('#tool-title')).to_have_text('Полный журнал автомобиля');await expect(p.locator('#tool-body')).to_contain_text('Проверка двигателя')
   await p.get_by_role('button',name='Загрузить ещё').click();await expect(p.locator('#tool-body')).to_contain_text('Запись со следующей страницы')
   await p.get_by_placeholder('Например, замена масла или 20.12.2026').fill('старое');await p.get_by_role('button',name='Найти',exact=True).click();await expect(p.locator('#tool-body')).to_contain_text('Старое обслуживание');await expect(p.locator('#tool-body')).not_to_contain_text('Запись со следующей страницы')
   assert await p.evaluate('qa.events.length')==0;await p.evaluate('qa.back()');await expect(p.locator('#tool-dialog')).not_to_be_visible()
   # PDF/book parent and explicit chat fallback.
   await p.get_by_role('button',name='Сервисная книжка',exact=True).click();await expect(p.locator('.book-list')).to_contain_text('Замена масла');await p.get_by_role('button',name='Отчёт для мастера PDF').click();await expect(p.locator('#tool-title')).to_have_text('Отчёт для мастера PDF');await p.evaluate('qa.back()');await expect(p.locator('.book-list')).to_contain_text('Замена масла');await p.locator('#tool-close').click()
   await p.get_by_role('button',name='Открыть полную историю в чате',exact=False).click();assert (await p.evaluate('qa.links.at(-1)'))=='https://t.me/autodoctor1_bot?start=garage_history';assert await p.evaluate('qa.events.join(",")')=='link,close';await expect(p.locator('#chat-fallback-link')).to_have_attribute('href','https://t.me/autodoctor1_bot?start=garage_history')
   await p.reload();await expect(p.locator('#workspace')).to_be_visible();await expect(p.locator('#nav-history')).to_have_attribute('aria-selected','true');assert await p.evaluate('localStorage.getItem("autodoctor.section.v1")')=='history'
   # Offline form does not submit or clear user input. Reconnecting with an open
   # dialog does not trigger a write or overwrite the draft.
   await p.locator('#nav-garage').click();await p.get_by_role('button',name='Записать ремонт').click();await p.locator('#edit-dialog input[name=title]').fill('Мой тестовый черновик');await p.context.set_offline(True);before=calls.count('service');await p.locator('#submit').click();await expect(p.locator('#form-error')).to_contain_text('Данные не отправлены');assert calls.count('service')==before;await expect(p.locator('#edit-dialog input[name=title]')).to_have_value('Мой тестовый черновик');await p.context.set_offline(False);await p.locator('#submit').click();await expect(p.locator('#edit-dialog')).not_to_be_visible();assert calls.count('service')==before+1
   # Native Back must never silently discard unfinished form input.
   await p.get_by_role('button',name='Записать ремонт').click();await p.locator('#edit-dialog input[name=title]').fill('Несохранённая запись');await p.evaluate('qa.back()');assert 'несохранённые' in (await p.evaluate('qa.lastConfirm'));await p.evaluate('qa.confirmAnswer(false)');await expect(p.locator('#edit-dialog input[name=title]')).to_have_value('Несохранённая запись');await p.evaluate('qa.back()');await p.evaluate('qa.confirmAnswer(true)');await expect(p.locator('#edit-dialog')).not_to_be_visible()
   # Refresh from active chat and fallback to local back on legacy clients.
   await p.locator('#nav-maintenance').click();await p.get_by_role('button',name='Вернуться к чату').click();assert await p.evaluate('qa.closeCount')==1
   assert not errors,errors;await p.close()
   # If a tool is unavailable, its ordinary entry button must stay inside
   # the app. A separate, explicit action is required to exit to the chat.
   available=False
   q,errs=await start(390)
   await q.locator('#nav-diagnosis').click();await q.get_by_role('button',name='Анализ звука',exact=False).click()
   await expect(q.locator('#tool-title')).to_have_text('Диагностика по звуку');assert await q.evaluate('qa.events.length')==0
   await q.get_by_role('button',name='Остаться в гараже').click();await expect(q.locator('#tool-dialog')).not_to_be_visible();assert await q.evaluate('qa.events.length')==0
   await q.get_by_role('button',name='С чего начать',exact=False).click();await q.get_by_role('button',name='Машина не заводится').click()
   await expect(q.locator('#tool-title')).to_have_text('Диагностика по симптомам');await q.get_by_role('button',name='Остаться в гараже').click();await expect(q.locator('#tool-title')).to_have_text('Помощник водителя')
   await q.get_by_role('button',name='Машина не заводится').click();await q.get_by_role('button',name='Продолжить в чате').click()
   assert await q.evaluate('qa.events.join(",")')=='link,close';assert await q.evaluate('qa.links.at(-1)')=='https://t.me/autodoctor1_bot?start=garage_diagnose'
   await expect(q.locator('#tool-dialog')).not_to_be_visible()
   await q.get_by_role('button',name='Посмотреть остаток проверок',exact=False).click();await expect(q.locator('#tool-title')).to_have_text('Остаток проверок');assert await q.evaluate('qa.events.length')==2
   await q.get_by_role('button',name='Продолжить в чате').click();assert await q.evaluate('qa.links.at(-1)')=='https://t.me/autodoctor1_bot?start=garage_limits';assert await q.evaluate('qa.events.join(",")')=='link,close,link,close'
   assert not errs,errs;await q.close();available=True
   for width in (320,375,430,768):
    q,errs=await start(width,BRIDGE.replace('isVersionAtLeast(){return true}','isVersionAtLeast(){return false}'))
    for name in ('diagnosis','costs','history','maintenance'):
     await q.locator('#nav-'+name).click();await expect(q.locator('#tab-'+name)).to_be_visible();assert await q.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),width
    await expect(q.locator('#nav-back')).to_be_visible();await q.locator('#nav-back').click();await expect(q.locator('#nav-history')).to_have_attribute('aria-selected','true');await q.get_by_role('button',name='Весь журнал и расширенный поиск').click();await expect(q.locator('#tool-body')).to_contain_text('Проверка двигателя');assert await q.evaluate('document.querySelector("#tool-dialog").scrollWidth <= document.querySelector("#tool-dialog").clientWidth'),width;await q.locator('#tool-close').click();assert not errs,errs;await q.close()
   await browser.close()
 finally:await runner.cleanup()
 print('NAV mobile browser QA PASS: five widths, native and fallback Back, nested tools, tool read retry, result/history, chat links, restored section, offline write protection.')

if __name__=='__main__':asyncio.run(run())
