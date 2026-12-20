import test from "node:test";
import assert from "node:assert/strict";
import worker,{GarageRelay} from "./worker.mjs";
const origin="https://garage.example",KEY="a".repeat(64),init="signature";
function body(id,status=200,extra={}){return {id,type:"result",status,body:JSON.stringify(extra)};}
function relay(handler){
  let r;const socket={readyState:1,send(m){
    if(m instanceof ArrayBuffer){const id=new TextDecoder().decode(m.slice(0,32)),seq=new DataView(m).getUint32(32);const a=handler({type:"binary",id,seq,length:m.byteLength-36});if(a)queueMicrotask(()=>r.webSocketMessage(socket,JSON.stringify(a)));return;}
    const v=JSON.parse(m),a=handler(v);if(a)queueMicrotask(()=>r.webSocketMessage(socket,JSON.stringify(a)));
  }};
  r=new GarageRelay({getWebSockets:()=>[socket]},{RELAY_KEY:KEY});return r;
}
test("static only and no arbitrary paths",async()=>{
  let path;const env={ASSETS:{fetch:async r=>{path=new URL(r.url).pathname;return new Response("html");}}};
  assert.equal((await worker.fetch(new Request(origin+"/app"),env)).status,200);
  assert.equal(path,"/index.html");
  assert.equal((await worker.fetch(new Request(origin+"/admin"),env)).status,404);
  assert.equal((await worker.fetch(new Request(origin+"/bridge/connect",{headers:{Upgrade:"websocket"}}),{RELAY_KEY:KEY})).status,403);
  assert.equal((await worker.fetch(new Request(origin+"/app/api",{method:"POST",headers:{Origin:"https://other.invalid"},body:"{}"}),{RELAY_KEY:KEY})).status,403);
});
test("API results and auth failure, no arbitrary forwarding",async()=>{
  const r=relay(m=>m.type==="api"?body(m.id,JSON.parse(m.body).initData==="signed"?200:401,{cars:[]}):null);
  const post=initData=>new Request(origin+"/app/api",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({initData,action:"view"})});
  assert.equal((await r.fetch(post("signed"))).status,200);
  assert.equal((await r.fetch(post("bad"))).status,401);
  assert.equal(r.pending.size,0);
});
test("upload authenticates first, bounded chunks with ack and cleanup",async()=>{
  let seen=0,total=0,cancelled=0;
  const r=relay(m=>{if(m.type==="upload_start")return {id:m.id,type:"ack"};if(m.type==="binary"){assert.equal(m.seq,seen++);assert.ok(m.length<=256*1024);total+=m.length;return {id:m.id,type:"chunk",seq:m.seq};}if(m.type==="upload_end"){assert.equal(m.total,total);assert.equal(m.seq,seen);return body(m.id,200,{saved:true});}if(m.type==="cancel")cancelled++;});
  const data=new Uint8Array(600000);
  const req=new Request(origin+"/app/upload",{method:"POST",headers:{"X-Telegram-Init-Data":init,"Content-Type":"multipart/form-data; boundary=example","Content-Length":String(data.length)},body:data});
  const response=await r.fetch(req);assert.equal(response.status,200);assert.equal((await response.json()).saved,true);assert.equal(total,600000);assert.equal(seen,3);assert.equal(cancelled,1);assert.equal(r.pending.size,0);
});
test("reject upload invalid signature without sending binary",async()=>{
  let bytes=0;
  const r=relay(m=>{if(m.type==="upload_start")return body(m.id,401);if(m.type==="binary")bytes++;});
  const res=await r.fetch(new Request(origin+"/app/upload",{method:"POST",headers:{"X-Telegram-Init-Data":"forged","Content-Type":"multipart/form-data; boundary=example"},body:new Uint8Array(100)}));
  assert.equal(res.status,401);assert.equal(bytes,0);
});
test("offline, oversized, malformed and bad-origin fail closed",async()=>{
  const r=new GarageRelay({getWebSockets:()=>[]},{RELAY_KEY:KEY});
  assert.equal((await r.fetch(new Request(origin+"/app/ready"))).status,503);
  assert.equal((await r.fetch(new Request(origin+"/app/api",{method:"POST",body:"{}"}))).status,503);
  const w=relay(()=>null);
  assert.equal((await w.fetch(new Request(origin+"/app/api",{method:"POST",headers:{"Content-Type":"application/json","Content-Length":"20000"},body:"{}"}))).status,413);
  assert.equal((await w.fetch(new Request(origin+"/app/upload",{method:"POST",headers:{"Content-Type":"text/plain"},body:"file"}))).status,401);
  assert.equal((await w.fetch(new Request(origin+"/app/api",{method:"POST",headers:{Origin:"https://wrong.test"},body:"{}"}))).status,403);
});
