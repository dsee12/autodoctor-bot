"""End-to-end lab with actual local Cloudflare workerd + real AutoDoctor API.
Start: cd edge && node local-lab.mjs
No production keys or data.
"""
import asyncio, json, os, tempfile, io
from pathlib import Path
from unittest.mock import patch
import aiohttp
from PIL import Image
import main as m
import edge_relay as e
import garage_tools as g
from test_pro_next import TOKEN,signed

ORIGIN="http://127.0.0.1:8789"

async def run():
    with tempfile.TemporaryDirectory() as temp, patch.object(m,"DB_PATH",Path(temp)/"garage.db"), patch.dict(os.environ,{"PLUS_STARS":"","ADMIN_TELEGRAM_ID":"","SUPPORT_AGENT_IDS":""}):
        m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,mileage,created_at) VALUES(1,1,'My car','ВАЗ','2114','2012','125000','test')")
            c.execute("INSERT INTO cars(id,user_id,name,make,model,created_at) VALUES(2,2,'OTHER_USER','Toyota','Camry','test')")
            c.execute("INSERT INTO personal_limits(uid,daily) VALUES(1,2)")
            m._save_selected(c,1,1)
        engine=g.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,m.build_diagnosis_analysis,asyncio.Semaphore(1))
        runner,port=await e.local_server(TOKEN,m.db,lambda uid:m.allowance(uid,"cars"),engine)
        event=asyncio.Event()
        task=asyncio.create_task(e.serve(TOKEN,port,ORIGIN,"a"*64,lambda ready:event.set() if ready else event.clear()))
        try:
            async with aiohttp.ClientSession() as session:
                await asyncio.wait_for(event.wait(),20)
                async with session.get(ORIGIN+"/app/ready") as r:assert r.status==200,await r.text()
                async with session.get(ORIGIN+"/app") as r:assert r.status==200 and "АвтоДоктор" in await r.text(),r.status
                for path in ["style.css","app.js","tools.js","catalog.json"]:
                    async with session.get(ORIGIN+"/app/"+path) as r:assert r.status==200,(path,r.status)
                async def api(uid=1,**body):
                    async with session.post(ORIGIN+"/app/api",json={"initData":signed(uid),"action":"view",**body}) as r:return r.status,await r.json()
                async def upload(meta,file=None,init=None):
                    f=aiohttp.FormData();f.add_field("meta",json.dumps(meta),content_type="application/json")
                    if file:f.add_field("file",file,filename="photo.jpg",content_type="image/jpeg")
                    async with session.post(ORIGIN+"/app/upload",data=f,headers={"X-Telegram-Init-Data":init if init is not None else signed(1)}) as r:return r.status,await r.json()
                code,r=await api();assert code==200 and r["cars"][0]["id"]==1 and "OTHER_USER" not in str(r),(code,r)
                code,r=await api(2,action="report",car=1);assert code==400,(code,r)
                code,r=await api(action="report",car=1);assert code==200 and r["pdf"].startswith("JVBER"),(code,r.keys())
                meta={"car":1,"kind":"text","symptoms":"При запуске частые щелчки","external":False,"operation":"c"*32}
                code,r=await upload(meta,init="bad");assert code==401,(code,r)
                code,r=await upload(meta);assert code==200 and r["saved"] and r["limits"]["text"]==1,(code,r)
                code,r=await upload(meta);assert code==200 and r["limits"]["text"]==1,(code,r)
                img=Image.effect_noise((1000,1000),70).convert("RGB");b=io.BytesIO();img.save(b,"JPEG",quality=95)
                code,r=await upload({"car":1,"kind":"car_photo"},b.getvalue());assert code==200 and r["photo"].startswith("data:image/jpeg"),(code,str(r)[:500])
                print("WORKER E2E PASS: TLS architecture simulated locally, static assets, actual WS, API, owner checks, PDF, authenticated multi-chunk photo and idempotent diagnosis.",flush=True)
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True);await runner.cleanup()

if __name__=="__main__":asyncio.run(run())
