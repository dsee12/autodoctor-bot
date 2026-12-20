"""Integration with real loopback Garage API; no actual credentials or cloud calls."""
import asyncio
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import aiohttp
from PIL import Image
import main as m
import garage_tools as g
import edge_relay as e
from test_pro_next import TOKEN,signed


class FakeSocket:
    def __init__(self):self.messages=asyncio.Queue()
    async def send_str(self, raw):await self.messages.put(json.loads(raw))
    async def get(self):return await asyncio.wait_for(self.messages.get(),5)


class EdgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        flags=patch.dict(os.environ,{"PLUS_STARS":"","ADMIN_TELEGRAM_ID":"","SUPPORT_AGENT_IDS":""})
        flags.start();self.addCleanup(flags.stop)
        db=patch.object(m,"DB_PATH",Path(self.temp.name)/"test.db");db.start();self.addCleanup(db.stop)
        m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,mileage,created_at) VALUES(1,1,'My car','ВАЗ','2114','2012','125000','test')")
            c.execute("INSERT INTO cars(id,user_id,name,make,model,created_at) VALUES(2,2,'OTHER_USER','Toyota','Camry','test')")
            c.execute("INSERT INTO personal_limits(uid,daily) VALUES(1,2)")
            m._save_selected(c,1,1)
        self.engine=g.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,m.build_diagnosis_analysis,asyncio.Semaphore(1))
        self.runner,port=await e.local_server(TOKEN,m.db,lambda uid:m.allowance(uid,"cars"),self.engine)
        self.addAsyncCleanup(self.runner.cleanup)
        self.session=aiohttp.ClientSession()
        self.addAsyncCleanup(self.session.close)
        self.ws=FakeSocket();self.conn=e.Connection(TOKEN,self.session,self.ws,port,self.temp.name)

    async def api(self,uid=1,**body):
        await self.conn.message(json.dumps({"id":"a"*32,"type":"api","body":json.dumps({"initData":signed(uid),"action":"view",**body})}))
        out=await self.ws.get();await asyncio.sleep(0)
        return out["status"],json.loads(out["body"])

    async def upload(self,meta,file=None,init=None,ident="b"*32):
        boundary="TestBoundary"
        raw=b"--TestBoundary\r\nContent-Disposition: form-data; name=\"meta\"\r\n\r\n"+json.dumps(meta).encode()+b"\r\n"
        if file is not None:raw+=b"--TestBoundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"file.bin\"\r\nContent-Type: application/octet-stream\r\n\r\n"+file+b"\r\n"
        raw+=b"--TestBoundary--\r\n"
        await self.conn.message(json.dumps({"type":"upload_start","id":ident,"initData":signed(1) if init is None else init,"contentType":"multipart/form-data; boundary="+boundary,"length":len(raw)}))
        ack=await self.ws.get()
        if ack["type"]=="result":return ack["status"],json.loads(ack["body"])
        self.assertEqual(ack["type"],"ack")
        seq=0
        for offset in range(0,len(raw),1024):
            chunk=raw[offset:offset+1024]
            await self.conn.binary(ident.encode()+seq.to_bytes(4,"big")+chunk)
            answer=await self.ws.get();self.assertEqual(answer,{"id":ident,"type":"chunk","seq":seq})
            seq+=1
        await self.conn.message(json.dumps({"type":"upload_end","id":ident,"seq":seq,"total":len(raw)}))
        answer=await self.ws.get();await asyncio.sleep(0)
        return answer["status"],json.loads(answer["body"])

    async def test_real_private_view_and_pdf(self):
        code,result=await self.api();self.assertEqual(code,200,result);self.assertEqual(result["cars"][0]["id"],1);self.assertNotIn("OTHER_USER",str(result))
        code,r=await self.api(uid=2,action="report",car=1);self.assertEqual(code,400,r)
        code,r=await self.api(action="report",car=1);self.assertEqual(code,200,r);self.assertTrue(r["pdf"].startswith("JVBER"))
    async def test_real_media_and_repeat(self):
        b=io.BytesIO();Image.new("RGB",(800,600),(125,150,170)).save(b,"JPEG")
        code,r=await self.upload({"car":1,"kind":"car_photo"},b.getvalue());self.assertEqual(code,200,r);self.assertTrue(r["photo"].startswith("data:image/jpeg"))
        meta={"car":1,"kind":"text","symptoms":"Машина не заводится, щелчки при запуске","external":False,"operation":"c"*32}
        code,r=await self.upload(meta);self.assertEqual(code,200,r);self.assertTrue(r["saved"]);self.assertEqual(r["limits"]["text"],1)
        code,r2=await self.upload(meta);self.assertEqual(code,200,r2);self.assertEqual(r["diagnosis"],r2["diagnosis"]);self.assertEqual(r2["limits"]["text"],1)
        self.assertFalse(list(Path(self.temp.name).glob("relay-*")))
    async def test_auth_and_discard(self):
        code,r=await self.upload({"car":1,"kind":"car_photo"},b"bad",init="bad");self.assertEqual(code,401,r);self.assertFalse(self.conn.uploads)
        await self.conn.message(json.dumps({"type":"upload_start","id":"c"*32,"initData":signed(1),"contentType":"multipart/form-data; boundary=abc","length":20}))
        self.assertEqual((await self.ws.get())["type"],"ack");self.assertTrue(self.conn.uploads)
        await self.conn.message(json.dumps({"type":"cancel","id":"c"*32}))
        self.assertFalse(self.conn.uploads);self.assertFalse(list(Path(self.temp.name).glob("relay-*")))
    async def test_settings_fail_closed(self):
        with patch.dict(os.environ,{"AUTODOCTOR_RELAY_KEY":"bad"}):self.assertIsNone(e.settings())
        with patch.dict(os.environ,{"AUTODOCTOR_RELAY_KEY":"a"*64,"AUTODOCTOR_EDGE_URL":"http://x.workers.dev"}):self.assertIsNone(e.settings())
        with patch.dict(os.environ,{"AUTODOCTOR_RELAY_KEY":"a"*64,"AUTODOCTOR_EDGE_URL":"https://x.workers.dev"}):self.assertEqual(e.settings()[0],"https://x.workers.dev")
