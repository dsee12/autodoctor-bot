/* Frontend state regression tests using a minimal DOM double. No network. */
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'webapp','app.js'),'utf8');
const names=['garage','diagnosis','costs','history','maintenance'];

function harness(){
  const node=()=>({hidden:false,disabled:false,open:false,textContent:'',value:'',children:[],dataset:{},attrs:{},events:{},tabIndex:0,classList:{toggle(){}},
    setAttribute(k,v){this.attrs[k]=v},addEventListener(k,f){this.events[k]=f},replaceChildren(...args){this.children=args},append(...args){this.children.push(...args)},
    querySelectorAll(){return this.children},showModal(){this.open=true},close(){this.open=false},focus(){this.focused=true}});
  const ids=new Map(), get=id=>{if(!ids.has(id))ids.set(id,node());return ids.get(id)};
  const tabs=names.map(name=>{const t=get('nav-'+name);t.dataset.tab=name;return t});
  const panels=names.map(name=>{const t=get('tab-'+name);t.id='tab-'+name;return t});
  const nav=node(), fields=[node(),node()];get('form-fields').children=fields;
  const doc={getElementById:get,createElement:node,addEventListener(){},querySelector(s){assert.equal(s,'.tabs');return nav},
    querySelectorAll(s){if(s==='[data-tab]')return tabs;if(s==='.tab-panel')return panels;if(s==='#refresh,#car-select,#change-km,[data-form],[data-chat],#submit')return ['refresh','car-select','change-km','form-service','submit'].map(get);throw Error('unknown selector '+s)}};
  const storage=new Map(),bridge={openTelegramLink(url){this.lastLink=url},BackButton:{show(){this.visible=true},hide(){this.visible=false}}};
  const win={Telegram:{WebApp:bridge},navigator:{onLine:true},localStorage:{getItem(k){return storage.get(k)},setItem(k,v){storage.set(k,v)}}};
  const context=vm.createContext({document:doc,window:win,AbortController,setTimeout,clearTimeout,console,Intl,crypto:require('node:crypto').webcrypto,
    FormData:class{constructor(target){this.entries=Object.entries(target.values||{})}[Symbol.iterator](){return this.entries[Symbol.iterator]()}}});
  vm.runInContext(source,context);vm.runInContext('initData="synthetic";render=()=>{};',context);
  const run=script=>vm.runInContext(script,context);
  const response=(status,result,headers={})=>({status,ok:status>=200&&status<300,headers:{get(k){return headers[k]??null}},json:async()=>result});
  const view={cars:[{id:1}],selected:1,stats:{},history:[],plans:[]};
  return {context,get,run,tabs,panels,nav,fields,response,view,storage,bridge,win};
}

test('slow view locks vehicle and write actions until response',async()=>{
  const h=harness();let release,calls=0;
  h.context.fetch=()=>{calls++;return new Promise(r=>release=r)};
  const task=h.run('load()');assert.equal(h.get('car-select').disabled,true);assert.equal(h.get('change-km').disabled,true);
  await h.run('load({car:2},"select")');assert.equal(calls,1);
  release(h.response(200,h.view));await task;
  assert.equal(h.get('car-select').disabled,false);assert.equal(h.run('model.selected'),1);
});

test('lost save reply retries the same operation and original payload',async()=>{
  const h=harness(),sent=[];h.context.fetch=async(_,options)=>{sent.push(JSON.parse(options.body));if(sent.length===1)throw Error('offline');return h.response(200,h.view)};
  h.run('formMode="service";formCar=1;operation="a".repeat(32)');
  const f=h.get('edit-form');f.values={title:'Oil',mileage:'1200',amount:'10'};const event={preventDefault(){},target:f};h.get('edit-dialog').open=true;
  await f.events.submit(event);
  assert.equal(h.get('edit-dialog').open,true);assert.equal(h.get('submit').textContent,'Повторить сохранение');assert.ok(h.fields.every(x=>x.disabled));
  assert.match(h.get('form-error').textContent,/Результат сохранения неизвестен/);
  f.values.title='Changed'; // disabled browser controls would normally prevent this
  await f.events.submit(event);assert.deepEqual(sent[0],sent[1]);assert.equal(h.get('edit-dialog').open,false);assert.ok(h.fields.every(x=>!x.disabled));
});

test('expired session stops requests and clearly explains recovery',async()=>{
  const h=harness();let calls=0;h.context.fetch=async()=>{calls++;return h.response(401,{error:'auth'})};
  await h.run('load()');assert.match(h.get('status').textContent,/Сессия истекла/);assert.equal(h.get('refresh').disabled,true);
  await h.run('load()');assert.equal(calls,1);
});

test('429 retry-after is displayed without falsely reporting a save',async()=>{
  const h=harness();h.context.fetch=async()=>h.response(429,{error:'busy'},{'Retry-After':'12'});
  await h.run('load()');assert.match(h.get('status').textContent,/12 сек/);assert.equal(h.get('refresh').disabled,false);
});

test('tab navigation maintains selected state and keyboard focus',()=>{
  const h=harness();h.run('selectTab("garage")');assert.equal(h.tabs[0].attrs['aria-selected'],'true');assert.equal(h.tabs[1].tabIndex,-1);
  h.nav.events.keydown({target:h.tabs[0],key:'ArrowRight',preventDefault(){}});
  assert.equal(h.tabs[1].attrs['aria-selected'],'true');assert.equal(h.panels[0].hidden,true);assert.equal(h.panels[1].hidden,false);assert.equal(h.tabs[1].focused,true);
});

test('tab history is bounded, follows user navigation and saves only a section name',()=>{
  const h=harness();h.run('model={cars:[{id:1}],selected:1};nativeBack=true;navigateTab("diagnosis");navigateTab("history");navigateTab("costs")');
  assert.equal(h.bridge.BackButton.visible,true);assert.equal(h.run('tab'),'costs');
  h.run('goBack()');assert.equal(h.run('tab'),'history');h.run('goBack()');assert.equal(h.run('tab'),'diagnosis');h.run('goBack()');assert.equal(h.run('tab'),'garage');assert.equal(h.bridge.BackButton.visible,false);
  h.run('navigateTab("diagnosis");navigateTab("costs");navigateTab("diagnosis");navigateTab("not-a-tab")');assert.equal(h.run('tab'),'diagnosis');assert.equal(h.run('trail.join(",")'),'garage');
  assert.deepEqual([...h.storage],[['autodoctor.section.v1','diagnosis']]);
});

test('deep link supports only known actions and leaves an actionable fallback',()=>{
  const h=harness();assert.equal(h.run('chat("history")'),true);assert.equal(h.bridge.lastLink,'https://t.me/autodoctor1_bot?start=garage_history');assert.equal(h.get('chat-fallback').hidden,false);
  h.bridge.openTelegramLink=()=>{throw Error('legacy')};assert.equal(h.run('chat("pdf")'),false);assert.equal(h.get('chat-fallback-link').href,'https://t.me/autodoctor1_bot?start=garage_pdf');
  assert.equal(h.run('chat("https://example.com")'),false);assert.equal(h.get('chat-fallback-link').href,'https://t.me/autodoctor1_bot?start=garage_pdf');
});

test('offline first load and retry preserve state without issuing requests offline',async()=>{
  const h=harness();let calls=0;h.context.fetch=async()=>{calls++;return h.response(200,h.view)};
  h.win.navigator.onLine=false;await h.run('load()');assert.equal(calls,0);assert.equal(h.get('retry-view').hidden,false);assert.match(h.get('connection').textContent,/Нет подключения/);
  h.win.navigator.onLine=true;await h.run('load()');assert.equal(calls,1);assert.equal(h.get('retry-view').hidden,true);assert.equal(h.get('connection').hidden,true);
});

test('failed save while offline never issues a mutation or changes its operation',async()=>{
  const h=harness();let calls=0;h.context.fetch=async()=>{calls++;return h.response(200,h.view)};
  h.run('formMode="service";formCar=1;operation="d".repeat(32)');const f=h.get('edit-form');f.values={title:'Oil'};h.get('edit-dialog').open=true;h.win.navigator.onLine=false;
  await f.events.submit({preventDefault(){},target:f});assert.equal(calls,0);assert.match(h.get('form-error').textContent,/Данные не отправлены/);assert.equal(h.run('operation'),'d'.repeat(32));assert.equal(h.run('pendingPayload'),null);
});

test('closing a dirty form confirms and preserves the draft if declined',()=>{
  const h=harness();h.run('formDirty=true');h.get('edit-dialog').open=true;let confirms=0;
  h.win.confirm=()=>{confirms++;return false};h.run('closeForm()');assert.equal(h.get('edit-dialog').open,true);assert.equal(h.run('formDirty'),true);
  h.win.confirm=()=>{confirms++;return true};h.run('closeForm()');assert.equal(h.get('edit-dialog').open,false);assert.equal(h.run('formDirty'),false);assert.equal(confirms,2);
});

test('modern Telegram receives the selected deep link before explicit close',()=>{
  const h=harness(),events=[];h.bridge.isVersionAtLeast=v=>v==='7.0';
  h.bridge.openTelegramLink=url=>events.push(['link',url]);h.bridge.close=()=>events.push(['close']);
  h.run('navigateTab("history")');assert.equal(h.run('chat("history")'),true);
  assert.deepEqual(events,[['link','https://t.me/autodoctor1_bot?start=garage_history'],['close']]);
  assert.equal(h.storage.get('autodoctor.section.v1'),'history');
});

test('legacy Telegram uses its existing automatic closure without a second close',()=>{
  const h=harness();let closed=0;h.bridge.isVersionAtLeast=()=>false;h.bridge.close=()=>closed++;
  assert.equal(h.run('chat("pdf")'),true);assert.equal(h.bridge.lastLink,'https://t.me/autodoctor1_bot?start=garage_pdf');assert.equal(closed,0);
});

test('link failure never closes the application and preserves manual recovery',()=>{
  const h=harness();let closed=0;h.bridge.openTelegramLink=()=>{throw Error('link error')};h.bridge.close=()=>closed++;
  assert.equal(h.run('chat("road")'),false);assert.equal(closed,0);
  assert.equal(h.get('chat-fallback').hidden,false);assert.equal(h.get('chat-fallback-link').href,'https://t.me/autodoctor1_bot?start=garage_road');
});

test('closure failure preserves the selected link and never resends it automatically',()=>{
  const h=harness();let opened=0;h.bridge.openTelegramLink=()=>opened++;h.bridge.close=()=>{throw Error('close error')};
  assert.equal(h.run('chat("sound")'),true);assert.equal(opened,1);
  assert.equal(h.get('chat-fallback').hidden,false);assert.equal(h.get('chat-fallback-link').href,'https://t.me/autodoctor1_bot?start=garage_sound');
});

test('open forms and tools block accidental direct chat exits',()=>{
  const h=harness();let opened=0,closed=0;h.bridge.openTelegramLink=()=>opened++;h.bridge.close=()=>closed++;
  h.get('edit-dialog').open=true;assert.equal(h.run('chat("history")'),false);h.run('returnToChat()');
  h.get('edit-dialog').open=false;h.get('tool-dialog').open=true;assert.equal(h.run('chat("pdf")'),false);h.run('returnToChat()');
  assert.equal(opened,0);assert.equal(closed,0);
});

test('all supported chat destinations use the correct fixed start parameter and closure sequence',()=>{
  const h=harness();let events=[];h.bridge.isVersionAtLeast=()=>true;
  h.bridge.openTelegramLink=url=>events.push(url);h.bridge.close=()=>events.push('close');
  for(const action of ['diagnose','sound','photo','obd','add','road','limits','pdf','history']){
    events=[];assert.equal(h.run('chat('+JSON.stringify(action)+')'),true);
    assert.deepEqual(events,['https://t.me/autodoctor1_bot?start=garage_'+action,'close']);
  }
  events=[];for(const invalid of ['','start','garage_history','https://example.com'])assert.equal(h.run('chat('+JSON.stringify(invalid)+')'),false);
  assert.deepEqual(events,[]);
});
