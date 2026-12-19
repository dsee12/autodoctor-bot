"use strict";
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;
let initData=tg?.initData||"", model=null, tab="garage", busy=false, formMode="", operation="", formCar=null;
const number=new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1});
const formatKm=n=>n===null||n===undefined?"Не указан":number.format(n)+" км";
const money=(n,c)=>new Intl.NumberFormat("ru-RU",{style:"currency",currency:c,maximumFractionDigits:2}).format(n/100);
const el=(tag,cls,content)=>{const a=document.createElement(tag);if(cls)a.className=cls;if(content!==undefined)a.textContent=String(content);return a;};
const replace=(node,...items)=>node.replaceChildren(...items);
const show=(id,yes)=>$(id).hidden=!yes;
function status(text="",error=false){$("status").textContent=text;$("status").classList.toggle("failure",error);show("status",Boolean(text));}
function selected(){return model?.cars.find(c=>c.id===model.selected)||null;}
function carName(c){return [c.make,c.model].filter(Boolean).join(" ")||c.name||"Автомобиль";}
function empty(parent,text){replace(parent,el("p","muted",text));}
async function request(action, params={}){
  const res=await fetch("/app/api",{method:"POST",headers:{"Content-Type":"application/json"},cache:"no-store",credentials:"same-origin",body:JSON.stringify({initData,action,...params})});
  let result;
  try{result=await res.json();}catch{throw Error("Сервер временно недоступен. Повтори позже.");}
  if(!res.ok)throw Error(result.error||"Не удалось выполнить действие.");
  return result;
}
async function load(params={},action="view"){
  if(busy||!initData||$("edit-dialog").open)return;
  busy=true;$("refresh").disabled=true;
  status("Обновляю данные…");
  try{model=await request(action,params);render();status("");}
  catch(e){if(model)render();status(e.message||"Не удалось загрузить гараж.",true);}
  finally{busy=false;$("refresh").disabled=false;}
}
function selectTab(name){
  tab=name;
  document.querySelectorAll("[data-tab]").forEach(b=>{const active=b.dataset.tab===name;b.classList.toggle("active",active);b.setAttribute("aria-selected",active?"true":"false");});
  document.querySelectorAll(".tab-panel").forEach(s=>s.hidden=s.id!=="tab-"+name);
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
function planRow(p){
  const r=el("div","list-row"),badge=el("div","list-badge","ТО"),content=el("div","list-content");
  content.append(el("strong","",p.title),el("small","",[p.date,p.mileage===null?null:formatKm(p.mileage)].filter(Boolean).join(" · ")||"Без даты"));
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
  renderChart($("cost-chart"),rows.map((r,i)=>row(r.month.slice(2),money(totals[i],c),[[r.fuel,"fuel-bar"],[r.service,"service-bar"]],max)),"Добавь стоимость обслуживания или заправку в боте.");
  const cycles=stats.fuelCycles||[],highest=Math.max(0,...cycles.map(x=>x[1]));
  renderChart($("fuel-chart"),cycles.map(x=>row(number.format(x[0]),number.format(x[1])+" л/100 км",[[x[1],"fuel-bar"]],highest)),"Нужны минимум две полные заправки с разным пробегом.");
}
function renderHistory(){
  const filter=$("history-filter").value;
  const rows=(model?.history||[]).filter(r=>filter==="all"||filter===r.kind);
  if(!rows.length)return empty($("history-list"),"Записей пока нет.");
  replace($("history-list"),...rows.map(r=>{
    const item=el("div","list-row"),content=el("div","list-content");
    item.append(el("div","list-badge",r.kind==="diag"?"ДИАГ":"ТО"));
    content.append(el("strong","",r.title|| (r.kind==="diag"?"Диагностика":"Обслуживание")));
    const meta=[r.date,r.mileage===null?null:formatKm(r.mileage),r.amount===null||!r.currency?null:money(r.amount,r.currency)].filter(Boolean).join(" · ");
    content.append(el("small","",meta));
    if(r.detail){const details=el("details");details.append(el("summary","","Подробности"),el("p","",r.detail));content.append(details);}
    item.append(content);return item;
  }));
}
function render(){
  const car=selected();show("no-cars",!car);show("workspace",!!car);show("no-session",false);
  if(!car)return;
  const stats=model.stats;
  replace($("car-select"),...model.cars.map(c=>{const o=el("option","",carName(c)+(c.name&&c.name!==carName(c)?" · "+c.name:""));o.value=String(c.id);return o;}));
  $("car-select").value=String(car.id);
  $("car-count").textContent=model.cars.length+" авто";
  $("car-metadata").textContent=[car.year,car.engine].filter(Boolean).join(" · ")||car.name;
  $("odometer").textContent=formatKm(car.mileage);
  $("diag-count").textContent=number.format(stats.diagCount);
  $("service-count").textContent=number.format(stats.serviceCount);
  $("fuel-count").textContent=number.format(stats.fuelCount);
  $("fuel-rate").textContent=stats.consumption==null?"—":number.format(stats.consumption);
  if(model.plans.length){replace($("next-plan"),planRow(model.plans[0]));replace($("plan-list"),...model.plans.map(planRow));}
  else {empty($("next-plan"),"Нет активных напоминаний.");empty($("plan-list"),"Запланируй следующее обслуживание.");}
  const km=stats.mileage||[],max=Math.max(0,...km.map(x=>x[1]));
  renderChart($("mileage-chart"),km.map(x=>row(x[0].slice(5),formatKm(x[1]),[[x[1],"km-bar"]],max)),"Появится после записей ТО или заправок с пробегом.");
  renderCosts();renderHistory();selectTab(tab);
}
function field(name,title,type,opts={}){
  const label=el("label","",title),input=type==="textarea"?el("textarea"):type==="select"?el("select"):el("input");
  input.name=name;if(input.tagName==="INPUT")input.type=type;
  for(const [k,v] of Object.entries(opts)){if(k!=="choices")input[k]=v;}
  if(opts.choices)for(const text of opts.choices){const option=el("option","",text);option.value=text;input.append(option);}
  label.append(input);return label;
}
function openForm(mode){
  if(!selected()||busy)return;
  formMode=mode;formCar=selected().id;
  operation=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  const car=selected(),today=new Date().toISOString().slice(0,10);
  $("form-car").textContent=carName(car);
  $("form-title").textContent={mileage:"Обновить пробег",service:"Добавить обслуживание",plan:"Запланировать ТО"}[mode];
  const mileage=field("mileage","Пробег, км","number",{min:mode==="plan"?1:0,max:3000000,step:1,required:mode==="mileage",value:mode==="mileage"&&car.mileage!=null?String(car.mileage):""});
  let fields;
  if(mode==="mileage") fields=[mileage];
  else if(mode==="service") fields=[field("title","Что сделано","text",{maxLength:120,required:true,placeholder:"Например, замена масла"}),field("date","Дата","date",{required:true,value:today,max:today,min:"1950-01-01"}),mileage,field("amount","Стоимость (необязательно)","text",{inputMode:"decimal",maxLength:12,placeholder:"4500"}),field("currency","Валюта","select",{choices:["RUB","EUR","USD"]}),field("details","Подробности","textarea",{maxLength:500,placeholder:"Укажи детали ремонта"})];
  else fields=[field("title","Что запланировать","text",{maxLength:75,required:true,placeholder:"Например, замена фильтра"}),field("date","Дата (или пробег)","date",{min:today}),mileage];
  replace($("form-fields"),...fields);show("form-error",false);
  $("edit-dialog").showModal();
}
$("edit-form").addEventListener("submit",async e=>{
  e.preventDefault();if(busy)return;busy=true;$("submit").disabled=true;show("form-error",false);
  const data=Object.fromEntries(new FormData(e.target));data.car=formCar;data.operation=operation;
  try{model=await request(formMode,data);$("edit-dialog").close();render();status("Сохранено в гараже.");}
  catch(err){$("form-error").textContent=err.message;show("form-error",true);}
  finally{$("submit").disabled=false;busy=false;}
});
$("close-dialog").addEventListener("click",()=>{if(!busy)$("edit-dialog").close();});
$("edit-dialog").addEventListener("cancel",e=>{if(busy)e.preventDefault();});
$("refresh").addEventListener("click",()=>load());$("car-select").addEventListener("change",e=>load({car:Number(e.target.value)},"select"));
$("currency").addEventListener("change",renderCosts);$("history-filter").addEventListener("change",renderHistory);
$("change-km").addEventListener("click",()=>openForm("mileage"));
document.addEventListener("click",e=>{const b=e.target.closest("button");if(!b)return;
  if(b.dataset.tab)selectTab(b.dataset.tab);
  if(b.dataset.open)selectTab(b.dataset.open);
  if(b.dataset.form)openForm(b.dataset.form);
  if(b.hasAttribute("data-close")&&tg?.close)tg.close();
});
if(initData){
  try{tg.ready();tg.expand();tg.setHeaderColor("#0e151d");tg.setBackgroundColor("#0e151d");}catch{}
  load();
}else{status("");show("no-session",true);$("refresh").disabled=true;}
