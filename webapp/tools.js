"use strict";
/* Private tools share the authenticated state and request-error handling of garage. */
(()=>{
  const dialog=$("tool-dialog"),body=$("tool-body"),error=$("tool-error");
  let working=false,changed=false,toolCar=null,photoToken=0,photoLoaded=null,pdfUrl=null;
  let toolTrail=[],retryRead=null,unresolved=false;
  const button=(label,fn,cls="secondary")=>{const b=el("button",cls,label);b.type="button";b.addEventListener("click",fn);return b;};
  const input=(title,type,opts={})=>{const l=field(opts.name||"value",title,type,opts);return [l,l.lastElementChild];};
  function fail(message){error.textContent=message;error.hidden=!message;}
  function lock(value){working=value;dialog.setAttribute("aria-busy",String(value));$("tool-close").disabled=value;$("tool-back").disabled=value;$("tool-retry").disabled=value;for(const b of body.querySelectorAll("button,input,textarea,select"))b.disabled=value||b.dataset.keepLocked==="true";}
  function operation(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");}
  function theme(value){document.documentElement.dataset.theme=value;$("theme").textContent=value==="light"?"☾":"☀";$("theme").setAttribute("aria-label",value==="light"?"Включить тёмную тему":"Включить светлую тему");try{localStorage.setItem("ad-theme",value);}catch{}try{const color=value==="light"?"#f4f6f1":"#101114";tg?.setHeaderColor(color);tg?.setBackgroundColor(color);tg?.setBottomBarColor?.(color);}catch{}}
  let initial="dark";try{if(localStorage.getItem("ad-theme")==="light")initial="light";}catch{}theme(initial);
  $("theme").addEventListener("click",()=>theme(document.documentElement.dataset.theme==="light"?"dark":"light"));
  async function rawApi(action,params={}){
    if(offline())throw new RequestError("Нет интернета. Подключись и повтори запрос.");
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
    try{return await response(await fetch("/app/api",{method:"POST",cache:"no-store",headers:{"Content-Type":"application/json"},signal:controller.signal,body:JSON.stringify({initData,action,...params})}));}
    catch(e){if(e instanceof RequestError)throw e;throw new RequestError("Нет устойчивой связи. Попробуй ещё раз.");}finally{clearTimeout(timer);}
  }
  async function response(res){let data;try{data=await res.json();}catch{}if(res.status===401){expired=true;throw new RequestError("Сессия истекла. Закрой и открой гараж заново.",401);}if(res.status===429)throw new RequestError("Сервер занят. Повтори через несколько секунд.",429);if(!res.ok)throw new RequestError(data?.error||"Сервис временно недоступен.",res.status);if(!data||typeof data!=="object")throw new RequestError("Не удалось прочитать ответ.");return data;}
  async function upload(meta,file){if(offline())throw new RequestError("Нет интернета. Подключись и повтори тот же запрос.");const form=new FormData();form.append("meta",JSON.stringify(meta));if(file)form.append("file",file);const c=new AbortController(),timer=setTimeout(()=>c.abort(),105000);try{return await response(await fetch("/app/upload",{method:"POST",headers:{"X-Telegram-Init-Data":initData},body:form,cache:"no-store",signal:c.signal}));}catch(e){if(e instanceof RequestError)throw e;throw new RequestError("Связь прервалась. Повтори тот же запрос или проверь историю перед новой диагностикой.");}finally{clearTimeout(timer);}}
  function clearPdf(){if(pdfUrl){URL.revokeObjectURL(pdfUrl);pdfUrl=null;}}
  function clearRetry(){retryRead=null;show("tool-retry",false);}
  function close(refresh=true){if(working)return false;dialog.close();clearPdf();replace(body);toolTrail=[];clearRetry();fail("");unresolved=false;show("tool-back",false);try{tg?.disableClosingConfirmation?.();}catch{}syncBack();if(expired){resetExpired();status("Сессия истекла. Открой гараж заново.",true);}else if(changed){changed=false;needsView=true;if(refresh!==false)load();}return true;}
  function back(){
    if(working){fail("Дождись завершения текущего действия.");return;}
    if(unresolved||expired||!toolTrail.length){close();return;}
    const previous=toolTrail.pop();clearPdf();toolCar=previous.car;$("tool-title").textContent=previous.title;$("tool-car").textContent=previous.label;
    replace(body,...previous.nodes);fail(previous.error);retryRead=previous.retry;show("tool-retry",Boolean(retryRead));
    show("tool-back",toolTrail.length>0);dialog.scrollTop=previous.scroll;try{previous.focus?.focus({preventScroll:true});}catch{}syncBack();
  }
  function toChat(action){if(!working&&!busy&&!expired&&close(false))chat(action);}
  window.garageToolsBack=back;
  $("tool-close").addEventListener("click",()=>close());$("tool-back").addEventListener("click",back);
  $("tool-retry").addEventListener("click",()=>{if(retryRead)task(retryRead,true);});
  dialog.addEventListener("cancel",e=>{e.preventDefault();back();});
  function sheet(title){
    if(working||busy||expired||unresolved||!selected())return false;
    if(dialog.open&&$("tool-title").textContent!==title){toolTrail.push({title:$("tool-title").textContent,label:$("tool-car").textContent,car:toolCar,nodes:Array.from(body.childNodes),error:error.hidden?"":error.textContent,retry:retryRead,scroll:dialog.scrollTop,focus:document.activeElement});}
    toolCar=selected().id;$("tool-title").textContent=title;$("tool-car").textContent=carName(selected());replace(body);fail("");clearRetry();clearPdf();
    if(!dialog.open){toolTrail=[];dialog.showModal();try{tg?.enableClosingConfirmation?.();}catch{}}
    show("tool-back",toolTrail.length>0);dialog.scrollTop=0;syncBack();return true;
  }
  function showResult(title,text,critical=false){const card=el("article","card answer"+(critical?" critical":""));card.append(el("h2","result-title",title),el("p","answer",text));return card;}
  async function task(fn,readOnly=false){if(working)return;fail("");clearRetry();lock(true);try{await fn();}catch(e){fail(e.message||"Не получилось выполнить запрос.");if(readOnly&&!expired&&(!e.code||e.code===429||e.code>=500)){retryRead=fn;show("tool-retry",true);}}finally{lock(false);}}
  // Fetch only the selected vehicle's photo, not every user's gallery. Never cache locally.
  window.garageToolsOnRender=()=>{
    const car=selected(),img=$("car-photo");if(!car){img.hidden=true;img.removeAttribute("src");photoLoaded=null;++photoToken;return;}
    if(car.id===photoLoaded&&car.hasPhoto&&!img.hidden)return;
    img.hidden=true;img.removeAttribute("src");photoLoaded=null;const token=++photoToken;
    if(!car.hasPhoto)return;
    rawApi("car_photo",{car:car.id}).then(result=>{if(token!==photoToken||selected()?.id!==car.id||expired)return;if(typeof result.photo==="string"&&result.photo.startsWith("data:image/jpeg;base64,")){img.src=result.photo;img.hidden=false;photoLoaded=car.id;}}).catch(()=>{});
  };
  function chatAlternative(title,action){
    if(!sheet(title))return;
    body.append(el("p","muted","Сейчас эта функция доступна в чате АвтоДоктора. Мини-приложение закроется только если ты выберешь переход."),
      button("Продолжить в чате",()=>toChat(action),"primary"),
      button("Остаться в гараже",back));
  }
  function diagnostic(kind="text",prefill=""){
    const titles={text:"Диагностика по симптомам",sound:"Диагностика по звуку",photo:"Диагностика по фото",obd:"Коды ошибок OBD-II"};
    if(!model?.diagnosticEnabled){const action=({text:"diagnose",obd:"obd",sound:"sound",photo:"photo"})[kind]||"diagnose";chatAlternative(titles[kind]||titles.text,action);return;}
    if(!sheet(titles[kind]||titles.text))return;
    const actual=kind==="obd"?"text":kind,car=toolCar;
    const [label,desc]=input(kind==="obd"?"Код и симптомы":"Что произошло?","textarea",{name:"symptoms",maxLength:1000,placeholder:kind==="obd"?"Например, P0300, двигатель троит":"Когда это уже произошло? Что было заметно?",value:prefill});
    let file=null;body.append(el("p","muted",actual==="sound"?"Загрузи уже имеющуюся запись или видео до 20 МБ. Не воспроизводи шум специально.":actual==="photo"?"Выбери уже имеющийся снимок детали или панели без номеров, документов и лиц (JPEG, PNG, WebP до 20 МБ).":"Опиши уже замеченные признаки. Не проводи пробную поездку или ремонт ради проверки."),label);
    if(actual!=="text"){
      const [fLabel,f]=input(actual==="photo"?"Снимок":"Запись или видео","file",{name:"file",accept:actual==="photo"?"image/jpeg,image/png,image/webp":"audio/*,video/*,.ogg,.m4a,.mp3,.wav,.mp4,.mov,.webm"});file=f;body.append(fLabel);
    }
    if(actual==="photo"){
      const b=button("На фото приборная панель",()=>{if(!desc.value.includes("Фото приборной панели"))desc.value=("Фото приборной панели. "+desc.value).slice(0,1000);});body.append(b);
    }
    const consent=el("label","consent"),check=el("input");check.type="checkbox";const info=el("span","",actual==="photo"?"Согласен передать уменьшенную копию фото, описание и параметры авто внешнему сервису анализа (Groq). Без согласия распознавание фото не выполняется.":"Дополнить локальную проверку внешним анализом (Groq). Будут переданы описание, параметры авто и числовые измерения звука, если есть. Без согласия работает локальный справочник.");consent.append(check,info);body.append(consent);
    const stage=el("div","question"),progress=el("div","tool-spinner");progress.hidden=true;body.append(stage,progress);
    let asked=[],pending=null;
    function valid(){if(actual==="text"&&desc.value.trim().length<3)throw new RequestError("Добавь описание симптомов.",400);if(actual!=="text"&&!file?.files?.[0])throw new RequestError("Выбери файл.",400);if(file?.files?.[0]?.size>20*1024*1024)throw new RequestError("Файл должен быть до 20 МБ.",400);if(actual==="photo"&&!check.checked)throw new RequestError("Подтверди согласие на обработку фото.",400);}
    async function send(){
      valid();pending=pending||{meta:{car,kind:actual,symptoms:desc.value.trim(),external:check.checked,operation:operation()},file:file?.files?.[0]};progress.textContent="Анализирую данные… Не закрывай окно.";progress.hidden=false;
      try{const r=await upload(pending.meta,pending.file);pending=null;unresolved=false;changed=Boolean(r.saved)||changed;replace(body,showResult(r.critical?"Сначала безопасность":r.saved?"Предварительный результат":"Результат",r.analysis||"Нет результата.",r.critical));if(r.saved){body.append(el("p","muted",`Сохранено в истории. Обычных проверок осталось: ${r.limits?.[actual]??"—"}.`));haptic("success");body.append(button("Посмотреть в истории",()=>{if(close())navigateTab("history");},"primary"));}else body.append(el("p","muted","Лимит не списан."));body.append(button("Готово",()=>close(),r.saved?"secondary":"primary"),button("Новая проверка",()=>diagnostic(kind)));}
      catch(e){if(e.code&&e.code<500&&e.code!==429){pending=null;for(const node of body.querySelectorAll("input,textarea"))delete node.dataset.keepLocked;replace(stage,button("Начать проверку",()=>task(guide),"primary"));}throw e;}
      finally{progress.hidden=true;unresolved=Boolean(pending);if(pending){changed=true;for(const node of body.querySelectorAll("input,textarea")){node.dataset.keepLocked="true";node.disabled=true;}replace(stage,button("Повторить тот же запрос",()=>task(send),"primary"));}}
    }
    async function guide(){
      if(pending)return send();
      // Safety check is useful even before a file is selected or consent given.
      if(desc.value.trim()){
        const r=await rawApi("guide",{car,symptoms:desc.value.trim(),asked});
        if(r.critical){replace(stage,showResult("Сначала безопасность",r.first,true),el("p","muted","Экстренная подсказка бесплатная. Лимит не списан."),button("Помощь в чате",()=>toChat("road"),"primary"),button("Закрыть проверку",()=>close()));return;}
        valid();
        if(r.question){const q=r.question;replace(stage,showResult("Уточним",q.text));for(const choice of q.options){stage.append(button(choice,()=>task(async()=>{asked.push(q.key);if(choice!=="Не знаю")desc.value=(desc.value+"\n"+choice).slice(0,1000);await guide();})));}stage.append(button("Пропустить и получить результат",()=>task(send),"primary"));return;}
      }
      await send();
    }
    stage.append(button("Начать проверку",()=>task(guide),"primary"));
  }
  function assistantHome(){if(!sheet("Помощник водителя"))return;body.append(el("p","muted","Я учту выбранную машину и помогу понять, какой следующий шаг выбрать."));for(const [label,kind,desc] of [["Машина не заводится","text","Машина не заводится. "],["Стук, свист или гул","sound","Посторонний звук. "],["Загорелся индикатор","photo","Фото приборной панели. "],["Есть код OBD-II","obd",""]])body.append(button(label,()=>diagnostic(kind,desc)));body.append(button("Выбрать значок вручную",lights),button("Помощь в чате",()=>toChat("road")));}
  const systems=[['Двигатель','Симптомы двигателя: ', 'Опиши уже замеченные признаки: запуск, потеря тяги, стук, перегрев или дым.'],['Тормоза','Симптомы тормозной системы: ','Опиши, что было заметно при торможении. При изменении торможения остановись безопасно.'],['Рулевое управление','Симптомы рулевого управления: ','Опиши изменение усилия, люфт или необычный звук. При нарушении управления не продолжай поездку.'],['Подвеска и колёса','Симптомы подвески или колёс: ','Опиши стук, вибрацию или видимое повреждение, которые уже заметил.'],['Электрика','Симптомы электрики: ','Опиши, что происходило с панелью, питанием или запуском.'],['Трансмиссия','Симптомы трансмиссии: ','Опиши уже замеченные рывки, шум, ошибки или затруднения переключения.']];
  function systemMap(){if(!sheet("Узлы автомобиля"))return;body.append(el("p","muted","Условная схема, не показания датчиков и не карта неисправностей твоей модели."));const grid=el("div","system-map"),advice=el("div","card system-advice");body.append(grid,advice);const btns=[];systems.forEach(([name,prefix,hint],i)=>{const b=button(name,()=>pick(i));b.setAttribute("aria-pressed","false");btns.push(b);grid.append(b);});function pick(i){btns.forEach((b,j)=>b.setAttribute("aria-pressed",String(i===j)));const [name,prefix,hint]=systems[i];replace(advice,el("h2","",name),el("p","muted",hint),button("Описать проблему",()=>diagnostic("text",prefix),"primary"));}pick(0);}
  function lights(){if(!sheet("Индикаторы панели"))return;body.append(el("p","muted","Выбери символ, который уже был виден. Цвет и значение сверяй с руководством своей машины."));task(async()=>{const r=await rawApi("lights");for(const item of r.lights){const d=el("details","card"),s=el("summary","",item.title);d.append(s,el("p","answer",item.advice));body.append(d);}},true);}
  function limits(){if(!model?.diagnosticEnabled){chatAlternative("Остаток проверок","limits");return;}if(!sheet("Остаток проверок"))return;task(async()=>{const r=await rawApi("limits");for(const [k,name] of [["text","Текст"],["sound","Звук"],["photo","Фото"]]){const row=el("div","limit-row");row.append(el("span","",name),el("strong","",r.limits[k]));body.append(row);}body.append(el("p","muted",`Бонусные текстовые: ${r.bonus}. Обновление дневных лимитов в 00:00 UTC.`));},true);}
  function carPhoto(){if(!sheet("Фото автомобиля"))return;const car=toolCar;body.append(el("p","muted","Фото хранится только в твоём гараже в уменьшенном виде, без метаданных. Не отправляется сервису анализа; не добавляй лица, номера и документы.") );const img=el("img","photo-review");img.alt="Фото автомобиля";img.hidden=true;const [label,f]=input("Выбрать снимок до 5 МБ","file",{name:"car_photo",accept:"image/jpeg,image/png,image/webp"});body.append(img,label);const save=button("Сохранить фото",()=>task(async()=>{const file=f.files[0];if(!file||file.size>5*1024*1024)throw new RequestError("Выбери фото до 5 МБ.",400);const r=await upload({car,kind:"car_photo"},file);img.src=r.photo;img.hidden=false;photoLoaded=null;changed=true;haptic("success");fail("");body.append(el("p","muted","Фото сохранено."));}),"primary");body.append(save,button("Удалить фото",()=>{const confirm=button("Да, удалить фото",()=>task(async()=>{await upload({car,kind:"remove_car_photo"});img.hidden=true;img.removeAttribute("src");photoLoaded=null;changed=true;confirm.remove();}));body.append(confirm);}));task(async()=>{const r=await rawApi("car_photo",{car});if(r.photo){img.src=r.photo;img.hidden=false;}},true);}
  function book(){if(!sheet("Электронная сервисная книжка"))return;const car=toolCar,list=el("div","book-list"),more=button("Следующая страница",()=>page(),"primary");let offset=0;body.append(el("p","muted","Записи обслуживания выбранной машины, от новых к старым."),list,more,button("Отчёт для мастера PDF",report));async function page(){await task(async()=>{const r=await rawApi("book",{car,offset});if(!r.records.length&&!offset)list.append(el("p","muted","Нет записей. Добавь первую запись через гараж."));for(const item of r.records){const row=el("div","list-row"),icon=el("div","list-badge","ТО"),content=el("div","list-content");content.append(el("strong","",item.title),el("small","",[displayDate(item.date),item.mileage?item.mileage+" км":null,item.amount!=null&&item.currency?money(item.amount,item.currency):null].filter(Boolean).join(" · ")));if(item.detail)content.append(el("p","",item.detail));row.append(icon,content);list.append(row);}more.hidden=r.next===null;offset=r.next;},true);}page();}
  function historyArchive(){
    if(!sheet("Полный журнал автомобиля"))return;
    const car=toolCar,[queryLabel,query]=input("Поиск по всему журналу","text",{maxLength:120,placeholder:"Например, замена масла или 20.12.2026"}),
      [categoryLabel,category]=input("Тип записей","select",{choices:["Все события","Ремонт и ТО","Диагностика","Заправки"]}),
      kinds=["all","service","diag","fuel"],list=el("div","book-list"),summary=el("p","muted","");
    let cursor=null,activeQuery="",activeKind="all",count=0;
    const find=button("Найти",()=>page(true),"primary"),more=button("Загрузить ещё",()=>page(false));
    more.hidden=true;
    function page(reset){
      if(working||(!reset&&!cursor))return;
      const requested=reset?null:cursor,term=reset?query.value.trim():activeQuery,kind=reset?kinds[category.selectedIndex]:activeKind;
      task(async()=>{
        const r=await rawApi("history_page",{car,category:kind,query:term,cursor:requested});
        if(!Array.isArray(r.records)||!(r.next===null||Array.isArray(r.next)))throw new RequestError("Не удалось прочитать страницу. Повтори загрузку.");
        const nodes=r.records.map(historyRow);
        if(reset){replace(list,...nodes);count=nodes.length;activeQuery=term;activeKind=kind;}
        else{list.append(...nodes);count+=nodes.length;}
        cursor=r.next;more.hidden=!cursor;
        summary.textContent=count?("Показано записей: "+count+(term?" · Поиск: "+term:"")):"По выбранным условиям записей нет.";
      },true);
    }
    query.addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();page(true);}});
    body.append(queryLabel,categoryLabel,find,summary,list,more);
    page(true);
  }
  function report(){if(!sheet("Отчёт для мастера PDF"))return;const car=toolCar;body.append(el("p","muted","PDF содержит данные выбранной машины, последние 12 диагностик и 20 записей ТО. Проверь личные сведения перед передачей мастеру."));const generate=button("Сформировать PDF",()=>task(async()=>{const r=await rawApi("report",{car});const bin=Uint8Array.from(atob(r.pdf),s=>s.charCodeAt(0));clearPdf();pdfUrl=URL.createObjectURL(new Blob([bin],{type:"application/pdf"}));const link=el("a","primary","Скачать AutoDoctor_report.pdf");link.href=pdfUrl;link.download="AutoDoctor_report.pdf";link.target="_blank";link.rel="noopener";body.append(link);generate.hidden=true;haptic("success");},true),"primary");body.append(generate,button("Получить файл в Telegram",()=>toChat("pdf")));}
  function estimate(){if(!sheet("Предварительная смета ремонта"))return;const [lc,currency]=input("Валюта","select",{choices:["RUB","EUR","USD"]});const [lp,parts]=input("Запчасти — от","text",{inputMode:"decimal",placeholder:"10000"}),[lph,partsHigh]=input("Запчасти — до (необязательно)","text",{inputMode:"decimal",placeholder:"14000"}),[ll,labor]=input("Работы — от","text",{inputMode:"decimal",placeholder:"5000"}),[llh,laborHigh]=input("Работы — до (необязательно)","text",{inputMode:"decimal",placeholder:"7000"}),[lr,reserve]=input("Запас, %","number",{min:0,max:50,step:1,value:"0"});const result=el("div","card");result.hidden=true;body.append(el("p","muted","Введи реальные предложения магазина или сервиса. Это калькулятор твоих цен, не рыночная оценка."),lc,lp,lph,ll,llh,lr,button("Рассчитать",()=>{try{const parse=s=>{if(!/^[0-9]{1,9}([,.][0-9]{1,2})?$/.test(s)||Number(s.replace(",","."))>100000000)throw Error("Проверь суммы.");const [a,b=""]=s.replace(",",".").split(".");return Number(a)*100+Number(b.padEnd(2,"0"));};const p=parse(parts.value),ph=partsHigh.value?parse(partsHigh.value):p,l=parse(labor.value),lh=laborHigh.value?parse(laborHigh.value):l,r=Number(reserve.value);if(ph<p||lh<l||!Number.isInteger(r)||r<0||r>50)throw Error("Проверь диапазоны и запас 0–50%.");const range=(a,b)=>a===b?money(a,currency.value):money(a,currency.value)+" — "+money(b,currency.value);replace(result,el("p","muted","Итого"),el("p","tool-total",range(p+l,ph+lh)),el("p","muted",`С запасом ${r}%: ${range(Math.ceil((p+l)*(100+r)/100),Math.ceil((ph+lh)*(100+r)/100))}`));result.hidden=false;fail("");}catch(e){fail(e.message);result.hidden=true;}},"primary"),result);}
  function parts(){if(!sheet("Поиск запчастей"))return;const car=selected(),[label,part]=input("Деталь или известный артикул","text",{maxLength:180,placeholder:"Например, передние тормозные колодки"});const result=el("div","card");result.hidden=true;body.append(el("p","muted","Подготовим поисковый запрос. Наличие, цену и совместимость должен подтвердить продавец по каталогу."),label,button("Подготовить поиск",()=>{const query=part.value.trim();if(query.length<2){fail("Укажи название детали.");return;}const q=[car.make,car.model,car.year,car.engine,query].filter(Boolean).join(" ").slice(0,350);const message=`${q}\nПрошу подтвердить номер детали и совместимость по каталогу, уточнить цену и наличие.`;const link=el("a","primary","Искать в Яндексе");link.href="https://yandex.ru/search/?text="+encodeURIComponent(q);link.target="_blank";link.rel="noopener noreferrer";link.addEventListener("click",e=>{if(tg?.openLink){e.preventDefault();tg.openLink(link.href);}});replace(result,el("p","part-query",message),el("p","muted","При открытии поиска будет передан только показанный запрос. VIN не добавляется автоматически."),link,button("Скопировать запрос продавцу",async()=>{try{await navigator.clipboard.writeText(message);fail("");haptic("success");}catch{fail("Копирование недоступно: выдели текст вручную.");}}));result.hidden=false;fail("");},"primary"),result);}
  document.addEventListener("click",e=>{const b=e.target.closest("[data-tool]");if(!b||busy||working||expired)return;try{tg?.HapticFeedback?.impactOccurred("light");}catch{}switch(b.dataset.tool){case "diag":diagnostic(b.dataset.kind);break;case "assistant":assistantHome();break;case "systems":systemMap();break;case "lights":lights();break;case "limits":limits();break;case "car_photo":carPhoto();break;case "book":book();break;case "history":historyArchive();break;case "report":report();break;case "estimate":estimate();break;case "parts":parts();break;}});
  if(model)window.garageToolsOnRender();
})();
