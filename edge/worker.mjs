// Fixed AutoDoctor application messages, not a general purpose network proxy.
// No database, no raw files in durable storage, no Telegram bot token at the edge.
const API_MAX=16384, MEDIA_MAX=20*1024*1024+65536, CHUNK=256*1024, RESPONSE_MAX=2*1024*1024;
const ASSETS={"/app":"/index.html","/app/":"/index.html","/app/app.js":"/app.js","/app/tools.js":"/tools.js","/app/style.css":"/style.css","/app/catalog.json":"/catalog.json"};
const HEADERS={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'none'; script-src 'self' https://telegram.org; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org","Permissions-Policy":"camera=(), microphone=(), geolocation=()"};
const ERR={offline:"Гараж временно не на связи. Бот продолжает работать в Telegram.",busy:"Сервер занят. Повтори через несколько секунд.",auth:"Открой приложение заново через Telegram.",large:"Файл или запрос слишком большой.",format:"Неверный формат.",timeout:"Связь прервалась. Повтори тот же запрос или проверь историю."};
function reply(status,error){return new Response(JSON.stringify({error}),{status,headers:{...HEADERS,"Content-Type":"application/json; charset=utf-8",...(status===429?{"Retry-After":"3"}:{})}});}
function decorate(r){const h=new Headers(r.headers);for(const [k,v] of Object.entries(HEADERS))h.set(k,v);return new Response(r.body,{status:r.status,headers:h});}
function validSecret(value){return typeof value==="string"&&/^[a-f0-9]{64}$/.test(value);}
function equal(a,b){if(typeof a!=="string"||typeof b!=="string"||a.length!==b.length)return false;let d=0;for(let i=0;i<a.length;i++)d|=a.charCodeAt(i)^b.charCodeAt(i);return d===0;}
function authorized(r,env){return validSecret(env.RELAY_KEY)&&equal(r.headers.get("Authorization"),"Bearer "+env.RELAY_KEY);}
function size(r,max){const raw=r.headers.get("Content-Length");if(raw===null)return null;if(!/^\d{1,10}$/.test(raw)||Number(raw)>max)return -1;return Number(raw);}
function originOK(r){const origin=r.headers.get("Origin");return !origin||origin===new URL(r.url).origin;}
function makeId(){return crypto.randomUUID().replaceAll("-","");}
function timedRead(reader,deadline){return new Promise((resolve,reject)=>{const t=setTimeout(()=>reject(new Error("timeout")),Math.max(1,deadline-Date.now()));reader.read().then(v=>{clearTimeout(t);resolve(v);},e=>{clearTimeout(t);reject(e);});});}
async function smallBody(r,max){const deadline=Date.now()+5000;let n=0;const chunks=[];const reader=r.body?.getReader();if(!reader)return "";try{while(true){const {done,value}=await timedRead(reader,deadline);if(done)break;n+=value.byteLength;if(n>max)throw new Error("large");chunks.push(value);}const all=new Uint8Array(n);let i=0;for(const c of chunks){all.set(c,i);i+=c.length;}return new TextDecoder("utf-8",{fatal:true}).decode(all);}finally{try{await reader.cancel();}catch{}reader.releaseLock();}}
function parseId(x){return typeof x==="string"&&/^[a-f0-9]{32}$/.test(x);}
const typeOK=t=>typeof t==="string"&&t.length<=250&&/^multipart\/form-data;\s*boundary=(?:"[-a-zA-Z0-9_'()+,.\/:=? ]{1,100}"|[-a-zA-Z0-9_'()+,.\/:=?]{1,100})$/i.test(t);
export default {async fetch(r,env){
  const u=new URL(r.url), p=u.pathname;
  if(r.method==="GET"&&Object.hasOwn(ASSETS,p)){
    return decorate(await env.ASSETS.fetch(new Request(new URL(ASSETS[p],u),{method:"GET",headers:{}})));
  }
  if(p==="/bridge/connect"&&r.method==="GET"){
    if(!authorized(r,env)||r.headers.get("Upgrade")?.toLowerCase()!=="websocket")return reply(403,ERR.auth);
    return env.GARAGE.get(env.GARAGE.idFromName("primary")).fetch(r);
  }
  if(p==="/healthz"&&r.method==="GET")return reply(200,"edge-ok");
  if(p==="/app/ready"&&r.method==="GET")return env.GARAGE.get(env.GARAGE.idFromName("primary")).fetch(r);
  if(r.method!=="POST"||!["/app/api","/app/upload"].includes(p))return reply(404,"Не найдено.");
  if(!originOK(r))return reply(403,ERR.auth);
  if(!validSecret(env.RELAY_KEY))return reply(503,ERR.offline);
  const max=p.endsWith("/api")?API_MAX:MEDIA_MAX;
  if(size(r,max)===-1)return reply(413,ERR.large);
  return env.GARAGE.get(env.GARAGE.idFromName("primary")).fetch(r);
}};
export class GarageRelay {
  constructor(ctx,env){this.ctx=ctx;this.env=env;this.pending=new Map();this.tick=0;this.count=0;}
  socket(){return this.ctx.getWebSockets("bot").find(s=>s.readyState===1);}
  async fetch(r){
    const p=new URL(r.url).pathname;
    if(p==="/bridge/connect"){
      if(r.method!=="GET"||!authorized(r,this.env)||r.headers.get("Upgrade")?.toLowerCase()!=="websocket")return reply(403,ERR.auth);
      const old=this.socket();if(old){this.closed(old);try{old.close(1000,"replaced");}catch{}}
      const pair=new WebSocketPair();this.ctx.acceptWebSocket(pair[1],["bot"]);return new Response(null,{status:101,webSocket:pair[0]});
    }
    const ws=this.socket();
    if(p==="/app/ready"&&r.method==="GET")return new Response(JSON.stringify({ready:!!ws}),{status:ws?200:503,headers:{...HEADERS,"Content-Type":"application/json"}});
    if(!ws)return reply(503,ERR.offline);
    if(!originOK(r)||r.method!=="POST"||!["/app/api","/app/upload"].includes(p))return reply(403,ERR.auth);
    const kind=p.endsWith("/api")?"api":"upload";
    // Fixed ceiling even before Telegram validates the user; no waiting queue.
    if(this.pending.size>=2||[...this.pending.values()].some(j=>j.kind===kind))return reply(429,ERR.busy);
    const tick=Math.floor(Date.now()/60000);if(tick!==this.tick){this.tick=tick;this.count=0;}if(this.count>=180)return reply(429,ERR.busy);
    const length=size(r,kind==="api"?API_MAX:MEDIA_MAX);if(length===-1)return reply(413,ERR.large);
    const contentType=r.headers.get("Content-Type")||"",initData=r.headers.get("X-Telegram-Init-Data")||"";
    if(kind==="api"&&!/^application\/json(?:;|$)/i.test(contentType))return reply(415,ERR.format);
    if(kind==="upload"&&(!typeOK(contentType)||!initData||initData.length>8192))return reply(401,ERR.auth);
    const id=makeId(),job={id,ws,kind,waiting:null,closed:false};this.pending.set(id,job);this.count++;
    try{
      if(kind==="api"){
        const body=await smallBody(r,API_MAX);
        let data;try{data=JSON.parse(body);}catch{return reply(400,ERR.format);}
        if(!data||typeof data!=="object"||typeof data.initData!=="string"||data.initData.length>8192)return reply(401,ERR.auth);
        return this.toResponse(await this.ask(job,{id,type:"api",body},"result",25000));
      }
      const accepted=await this.ask(job,{id,type:"upload_start",initData,contentType,length},"ack",6000);
      if(accepted.type==="result")return this.toResponse(accepted);
      const reader=r.body?.getReader();if(!reader)return reply(400,ERR.format);
      let total=0,seq=0;
      try{
        const deadline=Date.now()+42000;
        while(true){
          const {done,value}=await this.read(reader,deadline);
          if(done)break;
          for(let offset=0;offset<value.byteLength;offset+=CHUNK){
            const data=value.subarray(offset,offset+CHUNK);total+=data.byteLength;if(total>MEDIA_MAX)return reply(413,ERR.large);
            const frame=new Uint8Array(36+data.byteLength);frame.set(new TextEncoder().encode(id));new DataView(frame.buffer).setUint32(32,seq);frame.set(data,36);
            const a=await this.ask(job,frame.buffer,"chunk",Math.min(8000,Math.max(1,deadline-Date.now())));
            if(a.type==="result")return this.toResponse(a);if(a.seq!==seq)throw new Error("sequence");seq++;
          }
        }
      }finally{try{await reader.cancel();}catch{}reader.releaseLock();}
      if(!total||(length!==null&&total!==length))return reply(400,ERR.format);
      return this.toResponse(await this.ask(job,{id,type:"upload_end",total,seq},"result",65000));
    }catch(e){return reply(e?.message==="large"?413:503,e?.message==="large"?ERR.large:ERR.timeout);}
    finally{this.pending.delete(id);job.closed=true;if(job.waiting){clearTimeout(job.waiting.timer);job.waiting=null;}try{ws.send(JSON.stringify({id,type:"cancel"}));}catch{}}
  }
  read(reader,deadline){return timedRead(reader,deadline);}
  ask(job,message,expected,timeout){return new Promise((resolve,reject)=>{
    if(job.closed||job.waiting)return reject(new Error("offline"));
    const timer=setTimeout(()=>{job.waiting=null;reject(new Error("timeout"));},timeout);
    job.waiting={expected,resolve,reject,timer};
    try{job.ws.send(message instanceof ArrayBuffer?message:JSON.stringify(message));}
    catch(e){clearTimeout(timer);job.waiting=null;reject(e);}
  });}
  toResponse(r){if(r.type!=="result"||!Number.isInteger(r.status)||r.status<200||r.status>599||typeof r.body!=="string"||r.body.length>RESPONSE_MAX)return reply(503,ERR.offline);
    try{JSON.parse(r.body);}catch{return reply(503,ERR.offline);}
    return new Response(r.body,{status:r.status,headers:{...HEADERS,"Content-Type":"application/json; charset=utf-8",...(r.status===429?{"Retry-After":"3"}:{})}});
  }
  webSocketMessage(ws,message){
    if(typeof message!=="string"||message.length>RESPONSE_MAX+2048)return;
    let r;try{r=JSON.parse(message);}catch{return;}
    if(!r||!parseId(r.id))return;const j=this.pending.get(r.id),w=j?.waiting;
    if(!j||j.ws!==ws||!w||!(r.type===w.expected||r.type==="result"))return;
    clearTimeout(w.timer);j.waiting=null;w.resolve(r);
  }
  closed(ws){for(const j of this.pending.values())if(j.ws===ws){j.closed=true;if(j.waiting){const w=j.waiting;j.waiting=null;clearTimeout(w.timer);w.reject(new Error("offline"));}}}
  webSocketClose(ws){this.closed(ws);}
  webSocketError(ws){this.closed(ws);try{ws.close(1011,"connection lost");}catch{}}
}
