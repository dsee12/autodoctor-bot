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
  const context=vm.createContext({document:doc,window:{},AbortController,setTimeout,clearTimeout,console,Intl,crypto:require('node:crypto').webcrypto,
    FormData:class{constructor(target){this.entries=Object.entries(target.values||{})}[Symbol.iterator](){return this.entries[Symbol.iterator]()}}});
  vm.runInContext(source,context);vm.runInContext('initData="synthetic";render=()=>{};',context);
  const run=script=>vm.runInContext(script,context);
  const response=(status,result,headers={})=>({status,ok:status>=200&&status<300,headers:{get(k){return headers[k]??null}},json:async()=>result});
  const view={cars:[{id:1}],selected:1,stats:{},history:[],plans:[]};
  return {context,get,run,tabs,panels,nav,fields,response,view};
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
