"""Garage-only integration tests: no bot token, Telegram network, or live DB."""
import asyncio
import hashlib
import hmac
import json
import random
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from aiohttp.test_utils import TestClient, TestServer
import advanced
import extras
import miniapp

TOKEN="100000:synthetic_not_a_real_bot_token"
TODAY=datetime.now(timezone.utc).date().isoformat()


def signed(uid):
    data={"auth_date":str(int(time.time())),"user":json.dumps({"id":uid,"first_name":"Demo"},separators=(",",":")),"query_id":"test"}
    secret=hmac.digest(b"WebAppData",TOKEN.encode(),"sha256")
    data["hash"]=hmac.new(secret,"\n".join(f"{k}={v}" for k,v in sorted(data.items())).encode(),"sha256").hexdigest()
    return urlencode(data)


class GarageQuality(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"garage.sqlite"
        # Production column shapes used by the garage, copied without any data.
        with self.db() as c:
            c.executescript("""
            CREATE TABLE cars(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,name TEXT NOT NULL,make TEXT DEFAULT '',model TEXT DEFAULT '',year TEXT DEFAULT '',engine TEXT DEFAULT '',mileage TEXT DEFAULT '',created_at TEXT NOT NULL);
            CREATE TABLE user_settings(user_id INTEGER PRIMARY KEY,selected_car_id INTEGER);
            CREATE TABLE service_records(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,title TEXT NOT NULL,details TEXT DEFAULT '',mileage TEXT DEFAULT '',date TEXT NOT NULL,cost_minor INTEGER,currency TEXT);
            CREATE TABLE diagnostics(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,symptoms TEXT DEFAULT '',analysis TEXT DEFAULT '',created_at TEXT NOT NULL);
            CREATE TABLE maintenance(car_id INTEGER PRIMARY KEY REFERENCES cars(id) ON DELETE CASCADE,title TEXT NOT NULL,due TEXT,km INTEGER,notified INTEGER DEFAULT 0);
            CREATE TABLE maintenance_tasks(id INTEGER PRIMARY KEY,car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,title TEXT NOT NULL,due TEXT,km INTEGER,notified INTEGER DEFAULT 0,completed INTEGER DEFAULT 0,created_at TEXT NOT NULL);
            CREATE TABLE miniapp_ops(uid INTEGER NOT NULL,op_id TEXT NOT NULL,action TEXT NOT NULL,car_id INTEGER NOT NULL,created INTEGER NOT NULL,PRIMARY KEY(uid,op_id));
            INSERT INTO miniapp_ops VALUES(1,'old_receipt','service',1,1);
            """)
            advanced.init(c);extras.init(c);miniapp.init(c);miniapp.init(c)
            c.executemany("INSERT INTO cars(id,user_id,name,mileage,created_at) VALUES(?,?,?,?,?)",[(i,i,f"Car {i}","0" if i==1 else "1000",TODAY) for i in range(1,21)])
            c.executemany("INSERT INTO service_records(user_id,car_id,title,date,cost_minor,currency,mileage) VALUES(?,?,?,?,?,?,?)",[(1,1,"Oil",TODAY,1234,"EUR","0"),(2,2,"PRIVATE",TODAY,9999,"EUR","1000"),(1,1,"Old","2000-01-01",5555,"EUR","0")])

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=5);c.row_factory=sqlite3.Row;c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c;c.commit()
        except BaseException:
            c.rollback();raise
        finally:c.close()

    async def api(self,client,uid=1,**body):
        r=await client.post("/app/api",json={"initData":signed(uid),"action":"view",**body})
        return r,await r.json()

    def test_existing_database_migration_and_zero(self):
        with self.db() as c:
            self.assertEqual(tuple(c.execute("SELECT op_id,payload_hash FROM miniapp_ops").fetchone()),("old_receipt",None))
            self.assertEqual(miniapp.snapshot(c,1)["cars"][0]["mileage"],0)
        for value in (0,"0","1 234","1\u202f234","1\u00a0234"):
            self.assertEqual(miniapp.mileage(value),0 if value in (0,"0") else 1234)
        for value in (None,False,-100,"1.5","12 km","1,200","4000000"):
            self.assertIsNone(miniapp.mileage(value),repr(value))

    async def test_mileage_point_and_isolation(self):
        async with TestClient(TestServer(miniapp.make_app(TOKEN,self.db))) as client:
            for value in ("1","1250","1300"):
                r,s=await self.api(client,action="mileage",car=1,mileage=value)
                self.assertEqual(r.status,200);self.assertEqual(s["stats"]["mileage"][-1],[TODAY,int(value)])
            r,_=await self.api(client,action="mileage",car=1,mileage="1000")
            self.assertEqual(r.status,400)
            r,_=await self.api(client,uid=2,action="mileage",car=1,mileage="99999")
            self.assertEqual(r.status,400)
            r,s=await self.api(client,uid=2)
            self.assertEqual(r.status,200);self.assertEqual(s["stats"]["mileage"][-1],[TODAY,1000])
        with self.db() as c:
            self.assertEqual(tuple(c.execute("SELECT uid,car_id,km FROM miniapp_mileage").fetchone()),(1,1,1300))
            c.execute("DELETE FROM cars WHERE id=1") # synthetic fixture only
            self.assertEqual(c.execute("SELECT COUNT(*) FROM miniapp_mileage").fetchone()[0],0)

    async def test_idempotent_concurrent_write_and_payload_mismatch(self):
        data={"action":"service","car":1,"operation":"a"*32,"title":"<oil>","details":"test","mileage":"1200","amount":"12,50","currency":"EUR","date":TODAY}
        async with TestClient(TestServer(miniapp.make_app(TOKEN,self.db))) as client:
            results=await asyncio.gather(self.api(client,**data),self.api(client,**data))
            self.assertTrue(all(r.status==200 for r,_ in results),results)
            r,s=await self.api(client,**dict(data,title="Changed"))
            self.assertEqual(r.status,400);self.assertIn("уже использована",s["error"])
            r,s=await self.api(client,**data)
            self.assertEqual(r.status,200)
            self.assertEqual(s["stats"]["costs"]["EUR"][-1]["service"],2484)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM service_records WHERE title='<oil>'").fetchone()[0],1)

    async def test_plan_replay_and_invalid_input(self):
        async with TestClient(TestServer(miniapp.make_app(TOKEN,self.db))) as client:
            data={"action":"plan","car":1,"operation":"b"*32,"title":"Filter","date":"","mileage":"5000"}
            for _ in range(2):
                r,s=await self.api(client,**data);self.assertEqual(r.status,200);self.assertEqual(len(s["plans"]),1)
            r,_=await self.api(client,**dict(data,mileage="6000"));self.assertEqual(r.status,400)
            r,_=await self.api(client,**dict(data,operation="c"*32,mileage="-1"));self.assertEqual(r.status,400)
            r,_=await self.api(client,**dict(data,operation="d"*32));self.assertEqual(r.status,400)

    async def test_invalid_requests_do_not_exhaust_authenticated_budget(self):
        async with TestClient(TestServer(miniapp.make_app(TOKEN,self.db))) as client:
            for _ in range(190):
                r=await client.post("/app/api",json={"initData":"invalid","action":"view"});self.assertEqual(r.status,401);await r.read()
            r=await client.get("/app");self.assertEqual(r.status,200);await r.read()
            r,s=await self.api(client);self.assertEqual(r.status,200);self.assertEqual(s["selected"],1)
            self.assertNotIn("PRIVATE",str(s))

    async def test_twenty_users_bounded_work(self):
        async with TestClient(TestServer(miniapp.make_app(TOKEN,self.db))) as client:
            async def visit(uid):
                for _ in range(40):
                    r,s=await self.api(client,uid)
                    if r.status==200:return s["selected"],s["cars"][0]["name"]
                    self.assertEqual(r.status,429);self.assertGreaterEqual(int(r.headers["Retry-After"]),1)
                    await asyncio.sleep(.035+uid*.001)
                self.fail(f"No response for user {uid}")
            result=await asyncio.gather(*(visit(uid) for uid in range(1,21)))
            self.assertEqual(result,[(uid,f"Car {uid}") for uid in range(1,21)])

    async def test_workers_are_bounded_on_disconnect(self):
        started=threading.Event();release=threading.Event();lock=threading.Lock();active=0
        @contextmanager
        def delayed():
            nonlocal active
            with lock:
                active+=1
                if active==2:started.set()
            try:
                if not release.wait(5):raise RuntimeError("test timeout")
                with self.db() as c:yield c
            finally:
                with lock:active-=1
        async with TestClient(TestServer(miniapp.make_app(TOKEN,delayed))) as client:
            first=asyncio.create_task(self.api(client,1));second=asyncio.create_task(self.api(client,2))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait,3))
                first.cancel();await asyncio.gather(first,return_exceptions=True)
                r,_=await self.api(client,3);self.assertEqual(r.status,429)
                self.assertEqual(r.headers["Retry-After"],"2")
            finally:release.set();await asyncio.gather(second,return_exceptions=True)
            for _ in range(20):
                r,s=await self.api(client,3)
                if r.status==200:break
                await asyncio.sleep(.05)
            self.assertEqual(r.status,200);self.assertEqual(s["selected"],3)

    def test_costs_currency_boundaries_and_partial_fuel(self):
        with self.db() as c:
            for km,ml,full in [(100,30000,1),(200,10000,0),(500,20000,1),(600,5000,0)]:
                c.execute("INSERT INTO fuel_records(uid,car_id,km,ml,cost_minor,currency,full,created) VALUES(1,1,?,?,1000,'RUB',?,?)",(km,ml,full,TODAY))
            months,costs=advanced.cost_history(c,1,1)
            self.assertEqual(len(months),6);self.assertEqual(costs["EUR"][(TODAY[:7],"service")],1234)
            self.assertEqual(costs["RUB"][(TODAY[:7],"fuel")],4000)
            self.assertEqual(advanced.fuel_cycles(c,1,1),[(500,7.5)])
            self.assertAlmostEqual(extras.fuel_summary(c,1,1)["consumption"],7.5)

    def test_reverse_cycle_equivalence(self):
        rnd=random.Random(222)
        with self.db() as c:
            for _ in range(30):
                c.execute("DELETE FROM fuel_records WHERE uid=1") # synthetic fixture
                rows=[];km=100
                for i in range(rnd.randint(0,200)):
                    km+=rnd.choice([0,5,50,100]);amount=rnd.randint(1,50000);full=rnd.randint(0,1)
                    rows.append((km,amount,full))
                c.executemany("INSERT INTO fuel_records(uid,car_id,km,ml,cost_minor,currency,full,created) VALUES(1,1,?,?,1000,'RUB',?,?)",[(km,ml,full,TODAY) for km,ml,full in rows])
                reference=[];start=None;ml=0
                for km,amount,full in rows:
                    if start is not None:ml+=amount
                    if full:
                        if start is not None and km>start:reference.append((km,ml/(10*(km-start))))
                        start=km;ml=0
                output=advanced.fuel_cycles(c,1,1)
                self.assertEqual(len(output),len(reference[-6:]))
                for (km,rate),(rk,rr) in zip(output,reference[-6:]):self.assertEqual(km,rk);self.assertAlmostEqual(rate,rr)


if __name__=="__main__":unittest.main()
