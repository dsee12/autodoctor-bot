"""Developer-only visual preview. Loopback only; temp DB; exclusively synthetic
credentials, no real Telegram token, no actual bot or production data."""
import argparse
import json
import os
import tempfile
from datetime import datetime,timezone
from pathlib import Path
from aiohttp import web

def run():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8765)
    options=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="garage-demo-") as temp:
        for name in ("BOT_TOKEN","GROQ_API_KEY","ADMIN_TELEGRAM_ID","PLUS_STARS","SUPPORT_AGENT_IDS"):
            os.environ.pop(name,None)
        os.environ.update(DB_PATH=str(Path(temp)/"demo.db"),MEDIA_DIR=str(Path(temp)/"media"))
        import main as m
        import miniapp as w
        from test_pro_next import TOKEN,signed
        m.init_db()
        with m.db() as conn:
            conn.execute("INSERT INTO cars(id,user_id,name,make,model,year,engine,mileage,created_at) VALUES(1,1,'Моя Toyota','Toyota','Camry','2018','2.5 бензин','125000','2026-07-12')")
            conn.execute("INSERT INTO cars(id,user_id,name,make,model,year,engine,mileage,created_at) VALUES(2,1,'Вторая машина','Kia','Rio','2020','1.6','63400','2026-10-12')")
            m._save_selected(conn,1,1)
            now=datetime.now(timezone.utc)
            for i in range(6):
                year,month=divmod(now.year*12+now.month-1-i,12)
                conn.execute("INSERT INTO service_records(user_id,car_id,title,details,date,mileage,cost_minor,currency) VALUES(1,1,?,?,?,?,?,?)",
                    ("Замена масла и фильтра" if i==0 else "ТО","Синтетический пример",f"{year}-{month+1:02d}-01",str(125000-i*1000),680000-i*80000,"RUB"))
            for k,km in enumerate((123000,124000,125000)):
                conn.execute("INSERT INTO fuel_records(uid,car_id,km,ml,cost_minor,currency,full,created) VALUES(1,1,?,84000,550000,'RUB',1,?)",(km,now.date().isoformat()))
            conn.execute("INSERT INTO diagnostics(user_id,car_id,symptoms,analysis,created_at) VALUES(1,1,'Свист при холодном запуске','Синтетическая запись',?)",(now.isoformat(),))
        m.add_plan(1,1,"Замена воздушного фильтра",None,130000)
        app=w.make_app(TOKEN,m.db)
        # This route exists only in this intentionally standalone demo, never in miniapp.make_app.
        async def demo(request):
            return web.Response(text=(w.STATIC/"index.html").read_text().replace("https://telegram.org/js/telegram-web-app.js","/demo-sdk.js"),
                                content_type="text/html")
        async def sdk(request):
            return web.Response(text="window.Telegram={WebApp:{initData:"+json.dumps(signed())+",ready(){},expand(){},setHeaderColor(){},setBackgroundColor(){},close(){}}};",
                                content_type="text/javascript")
        app.router.add_get("/demo",demo)
        app.router.add_get("/demo-sdk.js",sdk)
        print(f"DEMO ONLY: http://127.0.0.1:{options.port}/demo",flush=True)
        web.run_app(app,host="127.0.0.1",port=options.port,access_log=None)
if __name__=="__main__":
    run()
