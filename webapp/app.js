"use strict";
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;
const TABS=Object.freeze(["garage","diagnosis","costs","history","maintenance"]);
const TAB_NAMES={garage:"Гараж",diagnosis:"Проверка",costs:"Расходы",history:"История",maintenance:"ТО"};
const NAV_KEY="autodoctor.section.v1";
function initialTab(){try{const saved=window.localStorage?.getItem(NAV_KEY);if(TABS.includes(saved))return saved;}catch{}return "garage";}
let initData=tg?.initData||"", model=null, tab=initialTab(), busy=false, expired=false, formMode="", operation="", formCar=null, pendingPayload=null, taskTarget=null;
let trail=tab==="garage"?[]:["garage"],lastViewAt=0,needsView=false,staleView=false;
let nativeBack=false,formDirty=false,confirming=false;
const number=new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1});
const formatKm=n=>n===null||n===undefined?"Не указан":number.format(n)+" км";
const money=(n,c)=>new Intl.NumberFormat("ru-RU",{style:"currency",currency:c,maximumFractionDigits:2}).format(n/100);
const displayDate=value=>typeof value==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(value)?value.split("-").reverse().join("."):value;
const el=(tag,cls,content)=>{const a=document.createElement(tag);if(cls)a.className=cls;if(content!==undefined)a.textContent=String(content);return a;};
const replace=(node,...items)=>node.replaceChildren(...items);
const show=(id,yes)=>$(id).hidden=!yes;
function status(text="",error=false){$("status").textContent=text;$("status").classList.toggle("failure",error);show("status",Boolean(text));}
function selected(){return model?.cars.find(c=>c.id===model.selected)||null;}
function carName(c){return [c.make,c.model].filter(Boolean).join(" ")||c.name||"Автомобиль";}
function empty(parent,text){replace(parent,el("p","muted",text));}
function haptic(type){try{tg?.HapticFeedback?.notificationOccurred(type);}catch{}}
function rememberTab(){try{window.localStorage?.setItem(NAV_KEY,tab);}catch{}}
function offline(){return window.navigator?.onLine===false;}
function connectState(){
  if(!initData||expired){show("connection",false);return;}
  const text=offline()?"Нет подключения к интернету."+(model?" Показаны последние загруженные данные.":" Проверь подключение."):staleView&&model?"Показаны последние загруженные данные. Обнови их, когда связь восстановится.":"";
  $("connection").textContent=text;show("connection",Boolean(text));
}
function showChatFallback(url){$("chat-fallback-link").href=url;show("chat-fallback",true);}
function offerChatFallback(){try{$("chat-fallback").scrollIntoView({block:"start"});$("chat-fallback-link").focus();}catch{scrollTop();}}
function chat(action){
  // Only an explicit chat action may leave the Mini App. Never close an open
  // form or tool (the tool's own explicit chat button first closes its sheet).
  if(busy||expired||$("edit-dialog").open||$("tool-dialog").open)return false;
  if(!["diagnose","sound","photo","obd","add","road","limits","pdf","history"].includes(action))return false;
  const url="https://t.me/autodoctor1_bot?start=garage_"+action;
  rememberTab();needsView=true;showChatFallback(url);
  let legacyAutoClose=false;
  try{legacyAutoClose=typeof tg?.isVersionAtLeast==="function"&&!tg.isVersionAtLeast("7.0");}catch{}
  try{
    if(typeof tg?.openTelegramLink!=="function"){offerChatFallback();return false;}
    tg.openTelegramLink(url);
  }catch{offerChatFallback();return false;}
  // Since Telegram Bot API 7.0 opening a Telegram link no longer closes
  // the Mini App. Request closure only after handing over the deep link.
  // Older clients already close it; avoid issuing an extra close there.
  if(!legacyAutoClose){
    try{if(typeof tg?.close==="function"){tg.close();return true;}}catch{}
    // If closure is unavailable or fails, leave a usable manual fallback.
    offerChatFallback();
  }
  return true;
}
function returnToChat(){
  if($("edit-dialog").open||$("tool-dialog").open)return;
  rememberTab();needsView=true;try{if(tg?.close){tg.close();return;}}catch{}
  if($("chat-fallback").hidden)showChatFallback("https://t.me/autodoctor1_bot");
  offerChatFallback();
}
function localToday(){return model?.today||new Date().toISOString().slice(0,10);}
function resetExpired(){model=null;show("workspace",false);show("no-cars",false);show("no-session",true);show("retry-view",false);show("chat-fallback",false);connectState();syncBack();}

function syncBack(){
  const editing=$("edit-dialog").open,tool=$("tool-dialog").open;
  const can=Boolean(initData&&!expired&&(editing||tool||(model&&selected()&&tab!=="garage")));
  const previous=trail[trail.length-1]||"garage";
  $("nav-back").textContent="‹ "+TAB_NAMES[previous];
  show("nav-back",can&&!editing&&!tool&&!nativeBack);
  if(nativeBack){try{can?tg.BackButton.show():tg.BackButton.hide();}catch{nativeBack=false;show("nav-back",can&&!editing&&!tool);}}
}
function goBack(){
  if($("edit-dialog").open){if(!busy)closeForm();return;}
  if($("tool-dialog").open){window.garageToolsBack?.();return;}
  if(tab!=="garage"&&model&&!expired){const previous=trail.pop()||"garage";selectTab(previous);rememberTab();show("chat-fallback",false);scrollTop();}
}
function confirmLeaving(message,accepted){
  if(confirming)return;
  confirming=true;
  const done=yes=>{confirming=false;if(yes)accepted();};
  try{if(tg?.showConfirm&&(!tg.isVersionAtLeast||tg.isVersionAtLeast("6.2"))){tg.showConfirm(message,done);return;}}catch{}
  // When neither client dialog works nor confirmation is available, retain the draft.
  try{done(typeof window.confirm==="function"&&window.confirm(message));}catch{done(false);}
}
function scrollTop(){try{window.scrollTo({top:0,behavior:"instant"});}catch{try{window.scrollTo(0,0);}catch{}}}
function adjustViewport(){
  const vv=window.visualViewport;if(!vv||!document.documentElement)return;
  const root=document.documentElement,field=document.activeElement;
  const input=field?.matches?.("textarea,input:not([type=button]):not([type=checkbox]):not([type=file]):not([type=submit])");
  const keyboard=Boolean(input&&window.innerHeight-vv.height>100);
  root.classList.toggle("keyboard-open",keyboard);
  root.style.setProperty("--ad-visible-height",`${Math.round(vv.height)}px`);
  root.style.setProperty("--ad-keyboard-inset",keyboard?`${Math.max(0,Math.round(window.innerHeight-vv.height-vv.offsetTop))}px`:"0px");
}

function setBusy(value){
  busy=value;
  $("workspace").setAttribute("aria-busy",String(value));
  for(const node of document.querySelectorAll("#refresh,#car-select,#change-km,[data-form],[data-chat],#submit")) node.disabled=value||expired;
  $("close-dialog").disabled=value;
  $("retry-view").disabled=value||expired;
  for(const field of $("form-fields").querySelectorAll("input,select,textarea")) field.disabled=value||expired||Boolean(pendingPayload);
}
class RequestError extends Error{
  constructor(message,code=0){super(message);this.code=code;}
}
async function request(action, params={}){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
  try{
    const res=await fetch("/app/api",{method:"POST",headers:{"Content-Type":"application/json"},cache:"no-store",credentials:"same-origin",signal:controller.signal,body:JSON.stringify({initData,action,...params})});
    let result=null;
    try{result=await res.json();}catch{}
    if(res.status===401){expired=true;throw new RequestError("Сессия истекла. Закрой гараж и открой его заново через Telegram.",401);}
    if(res.status===429){const wait=Number(res.headers.get("Retry-After"));throw new RequestError(Number.isFinite(wait)&&wait>0?`Подожди ${Math.ceil(wait)} сек. и повтори.`:"Слишком много запросов. Повтори немного позже.",429);}
    if(!res.ok)throw new RequestError(result?.error||"Сервер временно недоступен. Повтори позже.",res.status);
    if(!result||!Array.isArray(result.cars)||(result.selected!==null&&(!result.stats||!Array.isArray(result.plans)||!Array.isArray(result.history)))) throw new RequestError("Сервер вернул неполные данные. Повтори позже.");
    return result;
  }catch(e){if(e instanceof RequestError)throw e;throw new RequestError("Нет устойчивой связи. Попробуй ещё раз.");}
  finally{clearTimeout(timer);}
}
async function load(params={},action="view"){
  if(busy||expired||!initData||$("edit-dialog").open||$("tool-dialog").open)return;
  if(offline()){staleView=true;if(model)render();status("");connectState();show("loading",false);show("retry-view",true);return;}
  setBusy(true);
  show("retry-view",false);
  status("Обновляю данные…");
  const slow=setTimeout(()=>status("Связь медленная. Ещё загружаю данные…"),4500);
  try{model=await request(action,params);lastViewAt=Date.now();needsView=false;staleView=false;render();status("");}
  catch(e){if(expired)resetExpired();else{staleView=true;if(model)render();show("retry-view",true);}status(e.message||"Не удалось загрузить гараж.",true);}
  finally{clearTimeout(slow);show("loading",false);setBusy(false);connectState();}
}
function refreshWhenActive(force=false){if(!initData||expired||busy||offline()||document.visibilityState==="hidden"||$("edit-dialog").open||$("tool-dialog").open)return;if(force||needsView||Date.now()-lastViewAt>30000)load();}
function selectTab(name){
  if(!TABS.includes(name))return;
  tab=name;
  $("workspace").classList.toggle("compact",name!=="garage");
  document.querySelectorAll("[data-tab]").forEach(b=>{const active=b.dataset.tab===name;b.classList.toggle("active",active);b.setAttribute("aria-selected",active?"true":"false");b.tabIndex=active?0:-1;});
  document.querySelectorAll(".tab-panel").forEach(s=>s.hidden=s.id!=="tab-"+name);
  syncBack();
}
function navigateTab(name){
  if(!TABS.includes(name)||name===tab||expired||$("edit-dialog").open||$("tool-dialog").open)return;
  if(name==="garage")trail=[];else{const previous=trail.indexOf(name);if(previous>=0)trail=trail.slice(0,previous);else trail.push(tab);}
  selectTab(name);rememberTab();show("chat-fallback",false);
  try{tg?.HapticFeedback?.impactOccurred("light");}catch{}scrollTop();
}
function row(label,value,parts,max){
  const r=el("div","chart-row");r.append(el("time","",label),el("div","value",value));
  const track=el("div","track");
  for(const [amount,css] of parts){
    const piece=el("span",css);piece.style.width=(max>0?Math.max(0,Math.min(100,amount/max*100)):0)+"%";track.append(piece);
  }
  r.append(track);return r;
}
function renderChart(node,rows,emptyText){if(!rows.length)empty(node,emptyText);else replace(node,...rows);}
function planState(p){
  const date=p.date, km=p.mileage, current=selected()?.mileage, today=localToday();
  const days=date&&Number.isFinite(Date.parse(date))?Math.round((Date.parse(date)-Date.parse(today))/86400000):null;
  const distance=km!=null&&current!=null?km-current:null;
  if((days!==null&&days<=0)||(distance!==null&&distance<=0))return {rank:0,text:"Срок наступил",cls:"due"};
  if((days!==null&&days<=7)||(distance!==null&&distance<=1000))return {rank:1,text:"Скоро",cls:"soon"};
  return {rank:2,text:"Запланировано",cls:""};
}
function planRow(p,allowDone=false){
  const r=el("div","list-row"),badge=el("div","list-badge","ТО"),content=el("div","list-content");
  content.append(el("strong","",p.title),el("small","",[displayDate(p.date),p.mileage==null?null:formatKm(p.mileage)].filter(Boolean).join(" или ")||"Без даты"));
  const state=planState(p);content.append(el("span","plan-state "+state.cls,state.text));
  if(allowDone&&p.id&&["l","n"].includes(p.source)){
    const b=el("button","secondary plan-done","Отметить выполненным");b.type="button";b.dataset.form="complete_plan";b.dataset.task=String(p.id);b.dataset.source=p.source;content.append(b);
  }
  r.append(badge,content);return r;
}
function renderCosts(){
  const stats=model?.stats;if(!stats)return;
  const curr=$("currency");const active=curr.value;const codes=Object.keys(stats.costs||{});
  replace(curr,...(codes.length?codes:["RUB"]).map(c=>{const o=el("option","",c);o.value=c;return o;}));
  if(codes.includes(active))curr.value=active;
  const c=curr.value,rows=stats.costs[c]||[];
  const totals=rows.map(r=>r.fuel+r.service),max=Math.max(0,...totals);
  $("cost-total").textContent=rows.length?"Всего: "+money(totals.reduce((a,b)=>a+b,0),c):"Расходы ещё не записаны";
  renderChart($("cost-chart"),rows.map((r,i)=>row(r.month.slice(2),money(totals[i],c),[[r.fuel,"fuel-bar"],[r.service,"service-bar"]],max)),"Добавь стоимость обслуживания или заправку.");
  const cycles=stats.fuelCycles||[],highest=Math.max(0,...cycles.map(x=>x[1]));
  renderChart($("fuel-chart"),cycles.map(x=>row(number.format(x[0]),number.format(x[1])+" л/100 км",[[x[1],"fuel-bar"]],highest)),"Нужны минимум две полные заправки с разным пробегом.");
}
function historyRow(r){
  const item=el("div","list-row"),content=el("div","list-content");
  item.append(el("div","list-badge",r.kind==="diag"?"Д":r.kind==="fuel"?"АЗС":"ТО"));
  content.append(el("strong","",r.title||(r.kind==="diag"?"Диагностика":r.kind==="fuel"?"Заправка":"Обслуживание")));
  const meta=[displayDate(r.date),r.mileage==null?null:formatKm(r.mileage),r.amount==null||!r.currency?null:money(r.amount,r.currency)].filter(Boolean).join(" · ");
  content.append(el("small","",meta));
  if(r.detail){const details=el("details");details.append(el("summary","","Подробности"),el("p","",r.detail));if(r.truncated)details.append(el("p","muted","Показано начало длинной записи. Полный текст доступен в чате."));content.append(details);}
  item.append(content);return item;
}
function renderHistory(){
  const filter=$("history-filter").value;
  const query=$("history-search").value.trim().toLocaleLowerCase("ru-RU");
  const rows=(model?.history||[]).filter(r=>(filter==="all"||filter===r.kind)&&(!query||[r.title,r.detail,r.date,displayDate(r.date)].some(x=>String(x||"").toLocaleLowerCase("ru-RU").includes(query))));
  if(!rows.length)return empty($("history-list"),query||filter!=="all"?"Не найдено среди последних записей. Открой весь журнал для полного поиска.":"Записей пока нет.");
  replace($("history-list"),...rows.map(historyRow));
}

function render(){
  const car=selected();show("no-cars",!car);show("workspace",!!car);show("no-session",false);
  if(!car){syncBack();return;}
  const stats=model.stats;
  replace($("car-select"),...model.cars.map(c=>{const o=el("option","",carName(c)+(c.name&&c.name!==carName(c)?" · "+c.name:""));o.value=String(c.id);return o;}));
  $("car-select").value=String(car.id);
  $("car-count").textContent=model.carLimit==null?model.cars.length+" авто":`${model.cars.length} из ${model.carLimit} авто в гараже`;
  $("car-metadata").textContent=[car.year,car.engine].filter(Boolean).join(" · ")||car.name;
  $("odometer").textContent=formatKm(car.mileage);
  $("diag-count").textContent=number.format(stats.diagCount);
  $("service-count").textContent=number.format(stats.serviceCount);
  $("fuel-count").textContent=number.format(stats.fuelCount);
  $("fuel-rate").textContent=stats.consumption==null?"—":number.format(stats.consumption);
  if(model.plans.length){const plans=[...model.plans].sort((a,b)=>planState(a).rank-planState(b).rank);replace($("next-plan"),planRow(plans[0]));replace($("plan-list"),...plans.map(p=>planRow(p,true)));}
  else {empty($("next-plan"),"Нет активных напоминаний.");empty($("plan-list"),"Запланируй следующее обслуживание.");}
  const km=stats.mileage||[],max=Math.max(0,...km.map(x=>x[1]));
  renderChart($("mileage-chart"),km.map(x=>row(x[0].slice(5).split("-").reverse().join("."),formatKm(x[1]),[[x[1],"km-bar"]],max)),"Появится после обновления пробега, записи ТО или заправки.");
  renderCosts();renderHistory();selectTab(tab);window.garageToolsOnRender?.();
}
function field(name,title,type,opts={}){
  const label=el("label","",title),input=type==="textarea"?el("textarea"):type==="select"?el("select"):el("input");
  input.name=name;if(input.tagName==="INPUT")input.type=type;
  for(const [k,v] of Object.entries(opts)){if(k!=="choices")input[k]=v;}
  if(opts.choices)for(const text of opts.choices){const option=el("option","",text);option.value=text;input.append(option);}
  label.append(input);return label;
}
let catalogPromise=null;
function vehicleSuggestions(){
  const brand=$("form-fields").querySelector("input[name=make]"),modelInput=$("form-fields").querySelector("input[name=model]");
  if(!brand||!modelInput)return;
  if(!catalogPromise)catalogPromise=fetch("/app/catalog.json",{cache:"no-store",credentials:"same-origin"}).then(r=>r.ok?r.json():null).catch(()=>null);
  catalogPromise.then(catalog=>{
    if(!catalog||!brand.isConnected||!modelInput.isConnected)return;
    const brands=el("datalist"),models=el("datalist");brands.id="brand-options";models.id="model-options";
    const option=value=>{const o=el("option");o.value=value;return o;};
    const names=Object.keys(catalog);replace(brands,...names.map(option));
    const update=()=>{const key=brand.value.trim().toLocaleLowerCase("ru-RU");const make=["лада","lada","vaz"].includes(key)?"ВАЗ":names.find(b=>b.toLocaleLowerCase("ru-RU")===key);replace(models,...(catalog[make]||[]).map(option));};
    brand.setAttribute("list",brands.id);modelInput.setAttribute("list",models.id);brand.addEventListener("input",update);
    $("form-fields").append(brands,models);update();
  });
}
function openForm(mode,button){
  if(!model||busy||expired||(!selected()&&mode!=="add_car"))return;
  if(mode==="add_car"&&model.carLimit==null){chat("add");return;}
  if(mode==="add_car"&&model.cars.length>=model.carLimit){status("Лимит автомобилей достигнут. Остаток и тарифы доступны в чате.",true);return;}
  pendingPayload=null;formDirty=false;
  formMode=mode;formCar=selected()?.id??null;taskTarget=null;
  operation=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  const car=selected(),today=localToday(), adding=mode==="add_car";
  $("form-car").textContent=adding?"Укажи свою машину. Можно ввести любую марку и модель.":carName(car);
  $("form-title").textContent={mileage:"Обновить пробег",service:"Добавить обслуживание",plan:"Запланировать ТО",add_car:"Добавить авто",edit_car:"Редактировать авто",fuel:"Новая заправка",complete_plan:"Завершить напоминание"}[mode];
  const mileage=field("mileage","Пробег, км","number",{min:mode==="plan"?1:0,max:3000000,step:1,required:["mileage","fuel"].includes(mode),value:["mileage","fuel"].includes(mode)&&car?.mileage!=null?String(car.mileage):""});
  let fields;
  if(mode==="add_car"||mode==="edit_car"){
    const data=adding?{}:car;
    fields=[field("name","Название в гараже","text",{required:true,maxLength:120,value:data.name||"",placeholder:"Моя машина"}),field("make","Марка","text",{maxLength:120,value:data.make||"",placeholder:"Например, ВАЗ"}),field("model","Модель","text",{maxLength:120,value:data.model||"",placeholder:"Например, 2114"}),field("year","Год выпуска","text",{inputMode:"numeric",maxLength:4,value:data.year||"",placeholder:"2012"}),field("engine","Двигатель (если известен)","text",{maxLength:120,value:data.engine||"",placeholder:"1.6 бензин"})];
    if(adding)fields.push(mileage);
  }else if(mode==="fuel"){
    fields=[mileage,field("liters","Литры","text",{required:true,inputMode:"decimal",maxLength:10,placeholder:"42,5"}),field("amount","Общая стоимость","text",{required:true,inputMode:"decimal",maxLength:12,placeholder:"2450"}),field("currency","Валюта","select",{choices:["RUB","EUR","USD"]}),field("full","Тип заправки","select",{choices:["полный","частично"]})];
  }else if(mode==="complete_plan"){
    const p=model.plans.find(p=>String(p.id)===button?.dataset.task&&p.source===button?.dataset.source);
    if(!p)return;
    fields=[el("p","",`Отметить «${p.title}» выполненным? Напоминание перестанет приходить. Чтобы учесть расходы, отдельно добавь запись об обслуживании.`)];
    taskTarget={source:p.source,task_id:p.id};
  }else if(mode==="mileage") fields=[mileage];
  else if(mode==="service") fields=[field("title","Что сделано","text",{maxLength:120,required:true,placeholder:"Например, замена масла"}),field("date","Дата","date",{required:true,value:today,max:today,min:"1950-01-01"}),mileage,field("amount","Стоимость (необязательно)","text",{inputMode:"decimal",maxLength:12,placeholder:"4500"}),field("currency","Валюта","select",{choices:["RUB","EUR","USD"]}),field("details","Подробности","textarea",{maxLength:500,placeholder:"Укажи детали ремонта"})];
  else fields=[field("title","Что запланировать","text",{maxLength:75,required:true,placeholder:"Например, замена фильтра"}),field("date","Дата (или пробег)","date",{min:today}),mileage];
  replace($("form-fields"),...fields);show("form-error",false);
  if(["add_car","edit_car"].includes(mode))vehicleSuggestions();
  $("submit").textContent=mode==="complete_plan"?"Отметить выполненным":"Сохранить";
  $("edit-dialog").showModal();
  syncBack();
  try{tg?.enableClosingConfirmation?.();}catch{}
}
$("edit-form").addEventListener("submit",async e=>{
  e.preventDefault();if(busy||expired)return;
  if(offline()){$("form-error").textContent=pendingPayload?"Нет интернета. Повтор не отправлен; результат предыдущего сохранения пока неизвестен. Подключись и повтори с теми же данными.":"Нет интернета. Данные не отправлены. Проверь подключение и повтори сохранение.";show("form-error",true);return;}
  const data=pendingPayload||Object.fromEntries(new FormData(e.target));data.car=formCar;data.operation=operation;if(taskTarget)Object.assign(data,taskTarget);
  setBusy(true);show("form-error",false);$("submit").textContent="Сохраняю…";
  try{model=await request(formMode,data);lastViewAt=Date.now();pendingPayload=null;formDirty=false;staleView=false;$("edit-dialog").close();try{tg?.disableClosingConfirmation?.();}catch{}render();status("Сохранено в гараже.");haptic("success");connectState();}
  catch(err){
    // Network/5xx errors may mean the server committed but the reply was lost.
    // A retry must reuse the exact same operation ID and payload.
    if(!err.code||err.code>=500)pendingPayload=data;
    else if(err.code!==429&&err.code!==401)pendingPayload=null;
    $("form-error").textContent=err.message+(pendingPayload&&!expired?" Результат сохранения неизвестен. Повтори с теми же данными или закрой форму и проверь историю.":"");
    show("form-error",true);
  }
  finally{$("submit").textContent=pendingPayload?"Повторить сохранение":formMode==="complete_plan"?"Отметить выполненным":"Сохранить";setBusy(false);}
});
function closeForm(force=false){
  if(busy)return;
  if(force!==true&&(formDirty||pendingPayload)&&!expired){confirmLeaving(pendingPayload?"Результат сохранения неизвестен. Закрыть форму и проверить историю?":"Есть несохранённые изменения. Закрыть форму?",()=>closeForm(true));return;}
  const uncertain=Boolean(pendingPayload);pendingPayload=null;formDirty=false;
  $("edit-dialog").close();try{tg?.disableClosingConfirmation?.();}catch{}setBusy(false);
  syncBack();
  if(expired){resetExpired();status("Сессия истекла. Закрой гараж и открой его заново через Telegram.",true);}
  else if(uncertain)load();
}
$("close-dialog").addEventListener("click",()=>closeForm());
$("edit-dialog").addEventListener("cancel",e=>{e.preventDefault();closeForm();});
$("edit-form").addEventListener("input",()=>{formDirty=true;});$("edit-form").addEventListener("change",()=>{formDirty=true;});
$("refresh").addEventListener("click",()=>load());$("car-select").addEventListener("change",e=>load({car:Number(e.target.value)},"select"));
$("retry-view").addEventListener("click",()=>load());$("nav-back").addEventListener("click",goBack);
$("currency").addEventListener("change",renderCosts);$("history-filter").addEventListener("change",renderHistory);$("history-search").addEventListener("input",renderHistory);
$("change-km").addEventListener("click",()=>openForm("mileage"));
document.querySelector(".tabs").addEventListener("keydown",e=>{
  const tabs=Array.from(document.querySelectorAll("[data-tab]")),i=tabs.indexOf(e.target);
  if(i<0||!["ArrowLeft","ArrowRight","Home","End"].includes(e.key))return;
  e.preventDefault();const n=e.key==="Home"?0:e.key==="End"?tabs.length-1:(i+(e.key==="ArrowLeft"?-1:1)+tabs.length)%tabs.length;
  navigateTab(tabs[n].dataset.tab);tabs[n].focus();
});
document.addEventListener("click",e=>{const b=e.target.closest("button");if(!b)return;
  if(b.dataset.tab)navigateTab(b.dataset.tab);
  if(b.dataset.open)navigateTab(b.dataset.open);
  if(b.dataset.form)openForm(b.dataset.form,b);
  if(b.dataset.chat)chat(b.dataset.chat);
  if(b.hasAttribute("data-close"))returnToChat();
});
if(initData){
  try{tg.ready();tg.expand();tg.setHeaderColor("#101114");tg.setBackgroundColor("#101114");}catch{}
  try{if(tg.BackButton?.onClick&&tg.BackButton?.show&&tg.BackButton?.hide&&(!tg.isVersionAtLeast||tg.isVersionAtLeast("6.1"))){tg.BackButton.onClick(goBack);nativeBack=true;}}catch{}
  try{tg.onEvent?.("activated",()=>refreshWhenActive());}catch{}
  window.addEventListener?.("offline",()=>{staleView=true;connectState();});
  window.addEventListener?.("online",()=>{connectState();refreshWhenActive(true);});
  document.addEventListener("visibilitychange",()=>refreshWhenActive());
  window.visualViewport?.addEventListener?.("resize",adjustViewport);
  window.visualViewport?.addEventListener?.("scroll",adjustViewport);
  document.addEventListener("focusin",adjustViewport);document.addEventListener("focusout",()=>setTimeout(adjustViewport,0));adjustViewport();
  syncBack();connectState();
  load();
}else{status("");show("loading",false);show("no-session",true);$("refresh").disabled=true;}
