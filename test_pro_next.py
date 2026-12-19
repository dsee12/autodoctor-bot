"""Regression tests. Synthetic Telegram initData, temporary databases, no credentials."""
import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from urllib.parse import urlencode,parse_qsl
import numpy as np
from aiohttp.test_utils import TestClient,TestServer
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
import main as m
import miniapp as w
import acoustics as a
import media_tools

TOKEN="123456:synthetic_test_token_not_valid_for_telegram"

def signed(uid=1,now=None,extra=None):
    data={"auth_date":str(int(time.time()) if now is None else now),"user":json.dumps({"id":uid,"first_name":"Tester"},separators=(",",":")),"query_id":"synthetic"}
    if extra:data.update(extra)
    secret=hmac.digest(b"WebAppData",TOKEN.encode(),"sha256")
    data["hash"]=hmac.new(secret,"\n".join(f"{key}={value}" for key,value in sorted(data.items())).encode(),"sha256").hexdigest()
    return urlencode(data)


def tone(hz=1200,sec=4):
    return media_tools.measure(.3*np.sin(2*np.pi*hz*np.arange(sec*16000)/16000))

class NextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        env=patch.object(m,"DB_PATH",self.root/"test.db")
        env.start(); self.addCleanup(env.stop)
        self.addCleanup(patch.stopall)
        m.init_db();m.init_db()
        with m.db() as conn:
            conn.execute("INSERT INTO cars(id,user_id,name,make,model,mileage,created_at) VALUES(1,1,'My car','Toyota','Yaris','10000','test')")
            conn.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(2,2,'OTHER_USER','test')")
            conn.execute("INSERT INTO cars(id,user_id,name,created_at) VALUES(3,1,'Second car','test')")
            m._save_selected(conn,1,1)
            conn.execute("INSERT INTO diagnostics(id,user_id,car_id,symptoms,media_path,created_at) VALUES(1,1,1,'stutter','PRIVATE_PATH','2026-01-01')")
            conn.execute("INSERT INTO diagnostics(id,user_id,car_id,symptoms,created_at) VALUES(2,2,2,'OTHER_SECRET','2026-01-01')")
            self.assertTrue(a.save(conn,1,tone().features))
    def test_auth(self):
        self.assertEqual(w.validate_init_data(signed(),TOKEN),1)
        self.assertEqual(w.validate_init_data(signed(2,extra={"signature":"test"}),TOKEN),2)
        for raw in (signed(now=int(time.time())-3601),signed(now=int(time.time())+31), signed()+"&hash=0",
                    signed(extra={"chat_type":"group"}), signed().replace("Tester","Tamper"),"user=1"):
            with self.assertRaises((ValueError,TypeError)):
                w.validate_init_data(raw,TOKEN)
    async def test_http_and_isolation(self):
        async with TestClient(TestServer(w.make_app(TOKEN,m.db))) as client:
            response=await client.get("/app")
            self.assertEqual(response.status,200)
            self.assertIn("АвтоДоктор",await response.text())
            self.assertEqual(response.headers["Cache-Control"],"no-store")
            self.assertIn("script-src",response.headers["Content-Security-Policy"])
            response=await client.post("/app/api",json={"action":"view","initData":"forged"})
            self.assertEqual(response.status,401)
            response=await client.post("/app/api",json={"action":"view","initData":signed(),"user_id":2})
            data=await response.json()
            self.assertEqual(response.status,200)
            self.assertEqual(data["selected"],1)
            self.assertEqual({row["id"] for row in data["cars"]},{1,3})
            self.assertNotIn("OTHER",str(data));self.assertNotIn("PRIVATE_PATH",str(data))
            for action in ("view","select","mileage","service","plan"):
                response=await client.post("/app/api",json={"action":action,"initData":signed(),"car":2,"mileage":500,"operation":"a"*32})
                self.assertEqual(response.status,400,action)
            response=await client.post("/app/api",json={"action":"select","initData":signed(),"car":3})
            self.assertEqual((await response.json())["selected"],3)
            self.assertEqual(m.selected_car(1)["id"],3)
            response=await client.post("/app/api",json={"action":"mileage","initData":signed(),"car":1,"mileage":"999"})
            self.assertEqual(response.status,400)
            response=await client.post("/app/api",json={"action":"mileage","initData":signed(),"car":1,"mileage":"11000"})
            self.assertEqual(response.status,200);self.assertEqual(m.get_car(1,1)["mileage"],"11000")
    async def test_write_once(self):
        today=datetime.now(timezone.utc).date().isoformat()
        async with TestClient(TestServer(w.make_app(TOKEN,m.db))) as client:
            payload={"initData":signed(),"action":"service","car":1,"title":"<oil>","details":"test",
                "mileage":"12000","amount":"12,50","currency":"EUR","date":today,"operation":"a"*32}
            for _ in range(2):
                response=await client.post("/app/api",json=payload)
                self.assertEqual(response.status,200,await response.text())
            plan={"initData":signed(),"action":"plan","car":1,"title":"filter","mileage":"15000","date":"","operation":"b"*32}
            self.assertEqual((await client.post("/app/api",json=plan)).status,200)
            self.assertEqual((await client.post("/app/api",json=plan)).status,200)
            plan["operation"]="c"*32
            self.assertEqual((await client.post("/app/api",json=plan)).status,400)
            self.assertEqual((await client.post("/app/api",json=dict(payload,operation="d"*32,amount="-1"))).status,400)
        with m.db() as c:
            self.assertEqual(tuple(c.execute("SELECT title,cost_minor,currency FROM service_records").fetchone()),("<oil>",1250,"EUR"))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM service_records").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM maintenance_tasks").fetchone()[0],1)
        self.assertEqual(m.get_car(1,1)["mileage"],"12000")
    def test_feature_accuracy(self):
        for hz in (100,220,1200,2500):
            r=tone(hz)
            f=a.safe_features(r.features)
            self.assertIsNotNone(f)
            self.assertLessEqual(abs(f["peak"]-hz),10)
            self.assertGreater(f["stability"],.9)
        t=np.arange(64000)/16000
        result=media_tools.measure(.3*np.sin(2*np.pi*220*t)*(1+.5*np.sin(2*np.pi*5*t)))
        self.assertAlmostEqual(result.features["modulation"],5,delta=.5)
        noise=media_tools.measure(np.random.default_rng(42).normal(0,.1,len(t)))
        self.assertEqual(noise.features["stability"],0)
        self.assertIn("Источник звука",result)
        self.assertIsNone(a.safe_features({"version":2,"peak":float("inf")}))
    def test_private_sharing_and_revoke(self):
        with m.db() as c:
            self.assertFalse(a.share(c,1,1,"belt"))
            m.extras.set_feedback(c,1,1,"fixed","Private repair notes")
            self.assertFalse(a.share(c,2,1,"belt"))
            self.assertTrue(a.share(c,1,1,"belt"))
            self.assertEqual(a.aggregate(c),[]) # small groups suppressed
            self.assertFalse(a.revoke(c,2,1))
            self.assertEqual(a.state(c,1,1)["label"],"belt")
            self.assertIn("предыдущей записью",a.comparison(tone(220).features,a.previous(c,1,1)))
            self.assertIsNone(a.previous(c,2,1))
            m.extras.set_feedback(c,1,1,"unfixed")
            self.assertIsNone(a.state(c,1,1)["label"])
            m.extras.set_feedback(c,1,1,"fixed")
            self.assertTrue(a.share(c,1,1,"engine"))
            self.assertEqual(a.revoke_all(c,1),1)
            self.assertIsNotNone(a.state(c,1,1))
    async def test_consent_confirmation(self):
        with m.db() as c:
            m.extras.set_feedback(c,1,1,"fixed")
        msg=SimpleNamespace(chat=SimpleNamespace(id=1,type="private"),answer=AsyncMock())
        cb=SimpleNamespace(message=msg,from_user=SimpleNamespace(id=1),data="snd:pick:1:belt",answer=AsyncMock())
        state=m.FSMContext(storage=MemoryStorage(),key=StorageKey(bot_id=10,chat_id=1,user_id=1))
        await m.sound_callback(cb,state)
        with m.db() as c:self.assertIsNone(a.state(c,1,1)["label"])
        cb.data="snd:confirm:bad";await m.sound_callback(cb,state)
        with m.db() as c:self.assertIsNone(a.state(c,1,1)["label"])
        cb.data="snd:confirm:"+(await state.get_data())["sound_nonce"]
        await m.sound_callback(cb,state)
        with m.db() as c:self.assertEqual(a.state(c,1,1)["label"],"belt")
        cb.data="snd:remove:1";await m.sound_callback(cb,state)
        with m.db() as c:self.assertIsNone(a.state(c,1,1)["label"])
    def test_web_url(self):
        with patch.dict(os.environ,{"AUTODOCTOR_MINIAPP_URL":"","APP_URL":"https://example.fadehost.app"}):
            self.assertEqual(w.app_url(),"https://example.fadehost.app/app")
        for url in ("http://example.org","https://x:y@site.org","https://site.org/path","https://site.org?secret=x"):
            with patch.dict(os.environ,{"AUTODOCTOR_MINIAPP_URL":url}):
                self.assertEqual(w.app_url(),"")
