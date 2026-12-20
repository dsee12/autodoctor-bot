"""Garage V2: real SQLite, signed test initData, no Telegram or paid APIs."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from aiohttp.test_utils import TestClient,TestServer
import main as m
import miniapp as w
from test_pro_next import TOKEN,signed

class GarageV2(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        env=patch.object(m,'DB_PATH',Path(temp.name)/'test.db');env.start();self.addCleanup(env.stop)
        flags=patch.dict(os.environ,{'PLUS_STARS':'99','ADMIN_TELEGRAM_ID':'','SUPPORT_AGENT_IDS':''});flags.start();self.addCleanup(flags.stop)
        m.init_db()
        with m.db() as c:
            c.execute("ALTER TABLE cars ADD COLUMN brand TEXT NOT NULL DEFAULT ''")
            c.execute("INSERT INTO cars(id,user_id,name,make,model,mileage,created_at) VALUES(1,1,'My car','ВАЗ','2114','10000','test')")
            c.execute("INSERT INTO cars(id,user_id,name,mileage,created_at) VALUES(2,2,'OTHER_USER','10000','test')")
            m._save_selected(c,1,1)
    def app(self):return w.make_app(TOKEN,m.db,lambda uid:m.allowance(uid,'cars'))
    async def api(self,client,uid=1,**body):
        r=await client.post('/app/api',json={'initData':signed(uid),'action':'view',**body});return r.status,await r.json()
    async def test_car_limit_add_replay_and_legacy_brand(self):
        payload=dict(action='add_car',operation='a'*32,name='Second',make='ВАЗ',model='2114',year='2012',engine='1.6',mileage='1234')
        async with TestClient(TestServer(self.app())) as client:
            status,data=await self.api(client,**payload);self.assertEqual(status,400,data)
            status,data=await self.api(client,uid=3,**payload);self.assertEqual(status,200,data);self.assertEqual(data['carLimit'],1)
            cid=data['selected'];self.assertEqual(data['cars'][0]['model'],'2114')
            status,data=await self.api(client,uid=3,**payload);self.assertEqual(status,200,data);self.assertEqual(len(data['cars']),1)
            status,data=await self.api(client,uid=3,**dict(payload,name='Changed'));self.assertEqual(status,400,data)
            status,data=await self.api(client,uid=3,**dict(payload,operation='b'*32));self.assertEqual(status,400,data)
        with m.db() as c:
            self.assertEqual(tuple(c.execute('SELECT brand,make,model,mileage FROM cars WHERE id=?',(cid,)).fetchone()),('ВАЗ','ВАЗ','2114','1234'))
    async def test_concurrent_add_cannot_exceed_limit(self):
        async with TestClient(TestServer(self.app())) as client:
            results=await asyncio.gather(*(self.api(client,uid=5,action='add_car',operation=i*32,name='Car '+i) for i in ('a','b')))
            self.assertEqual(sorted(x[0] for x in results),[200,400],results)
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM cars WHERE user_id=5').fetchone()[0],1)
    async def test_edit_preserves_history_and_mileage(self):
        data=dict(action='edit_car',car=1,operation='c'*32,name='Новая',make='ВАЗ',model='2114',year='2009',engine='1.6')
        async with TestClient(TestServer(self.app())) as client:
            status,_=await self.api(client,uid=2,**data);self.assertEqual(status,400)
            status,result=await self.api(client,**dict(data,year='3000'));self.assertEqual(status,400)
            status,result=await self.api(client,**data);self.assertEqual(status,200,result);self.assertEqual(result['cars'][0]['mileage'],10000)
        with m.db() as c:self.assertEqual(tuple(c.execute('SELECT name,model,brand FROM cars WHERE id=1').fetchone()),('Новая','2114','ВАЗ'))
    async def test_fuel_in_history_and_dedup(self):
        data=dict(action='fuel',car=1,operation='d'*32,mileage='10000',liters='42,500',amount='2450,10',currency='RUB',full='полный')
        async with TestClient(TestServer(self.app())) as client:
            for _ in range(2):
                status,result=await self.api(client,**data);self.assertEqual(status,200,result);self.assertEqual(result['stats']['fuelCount'],1)
            self.assertEqual(result['history'][0]['kind'],'fuel');self.assertEqual(result['history'][0]['amount'],245010)
            status,_=await self.api(client,**dict(data,operation='e'*32,mileage='9999'));self.assertEqual(status,400)
            status,_=await self.api(client,**dict(data,operation='e'*32,liters='0'));self.assertEqual(status,400)
            status,_=await self.api(client,uid=2,**data);self.assertEqual(status,400)
    async def test_plan_completion_scoped_and_idempotent(self):
        with m.db() as c:
            c.execute("INSERT INTO maintenance_tasks(id,car_id,title,km,created_at) VALUES(3,1,'Oil',11000,'test')")
            c.execute("INSERT INTO maintenance_tasks(id,car_id,title,km,created_at) VALUES(4,2,'Private',11000,'test')")
            c.execute("INSERT INTO maintenance(car_id,title,km) VALUES(1,'Legacy',11000)")
        async with TestClient(TestServer(self.app())) as client:
            status,result=await self.api(client);self.assertEqual(status,200);self.assertEqual({(p['source'],p['id']) for p in result['plans']},{('l',1),('n',3)})
            data=dict(action='complete_plan',car=1,operation='e'*32,source='n',task_id=4)
            status,_=await self.api(client,**data);self.assertEqual(status,400)
            data['task_id']=3
            for _ in range(2):
                status,result=await self.api(client,**data);self.assertEqual(status,200,result);self.assertEqual(len(result['plans']),1)
            status,result=await self.api(client,**dict(data,operation='f'*32,source='l',task_id=1));self.assertEqual(status,200,result);self.assertEqual(result['plans'],[])
        with m.db() as c:self.assertEqual(c.execute('SELECT completed FROM maintenance_tasks WHERE id=4').fetchone()[0],0)
    async def test_chat_deep_links_use_existing_flows(self):
        state=AsyncMock();message=SimpleNamespace(text='',from_user=SimpleNamespace(id=1),chat=SimpleNamespace(id=1,type='private'),answer=AsyncMock())
        for entry,name,extra in [('garage_diagnose','diagnosis_start',()),('garage_sound','quick_media',(m.BTN_SOUND,)),('garage_photo','quick_media',(m.BTN_PHOTO,)),('garage_obd','obd_start',()),('garage_add','add_car',()),('garage_road','road_help',None),('garage_limits','my_limits',())]:
            message.text='/start '+entry
            with patch.object(m,name,new_callable=AsyncMock) as target:
                await m.cmd_start(message,state)
                target.assert_awaited_once_with(message,*(() if extra is None else (state,*extra)))

if __name__=='__main__':unittest.main()
