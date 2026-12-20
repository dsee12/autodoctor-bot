"""Local integration: signed test Telegram requests, no live bot or external API."""
import asyncio
import base64
import io
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import AsyncMock,patch
from aiohttp import FormData
from aiohttp.test_utils import TestClient,TestServer
from PIL import Image
import numpy as np
import main as m
import miniapp as w
import garage_tools as g
from test_pro_next import TOKEN,signed

class GarageMax(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        env=patch.object(m,'DB_PATH',Path(temp.name)/'test.db');env.start();self.addCleanup(env.stop)
        flags=patch.dict(os.environ,{'PLUS_STARS':'','ADMIN_TELEGRAM_ID':'','SUPPORT_AGENT_IDS':''});flags.start();self.addCleanup(flags.stop)
        m.init_db()
        with m.db() as c:
            c.execute("INSERT INTO cars(id,user_id,name,make,model,year,mileage,created_at) VALUES(1,1,'My car','ВАЗ','2114','2012','125000','test')")
            c.execute("INSERT INTO cars(id,user_id,name,make,model,created_at) VALUES(2,2,'OTHER_USER','Toyota','Camry','test')")
            c.execute("INSERT INTO personal_limits(uid,daily) VALUES(1,2)")
            m._save_selected(c,1,1)
        self.engine=g.DiagnosticEngine(m.db,m.allowance,m.bonus_balance,m.critical_warnings,m.build_diagnosis_analysis,asyncio.Semaphore(1))
    def app(self):return w.make_app(TOKEN,m.db,lambda uid:m.allowance(uid,'cars'),self.engine)
    async def api(self,client,uid=1,**body):
        r=await client.post('/app/api',json={'initData':signed(uid),'action':'view',**body});return r.status,await r.json()
    async def up(self,client,uid=1,file=None,auth=True,**meta):
        form=FormData();form.add_field('meta',json.dumps(meta),content_type='application/json')
        if file is not None:form.add_field('file',file,filename='arbitrary.bin',content_type='application/octet-stream')
        r=await client.post('/app/upload',data=form,headers={'X-Telegram-Init-Data':signed(uid) if auth else 'bad'});return r.status,await r.json()
    def jpg(self):
        b=io.BytesIO();Image.new('RGB',(800,600),(125,150,170)).save(b,'JPEG',exif=b'Exif\x00\x00');return b.getvalue()
    def wav(self):
        b=io.BytesIO();pcm=(np.sin(np.arange(64000)*2*np.pi*1200/16000)*10000).astype('<i2').tobytes()
        with wave.open(b,'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000);f.writeframes(pcm)
        return b.getvalue()
    async def test_real_text_diagnosis_and_idempotent_shared_limits(self):
        data=dict(car=1,kind='text',symptoms='При запуске частые щелчки',external=False,operation='a'*32)
        with patch.object(m,'analyze_with_groq',new_callable=AsyncMock) as external:
            async with TestClient(TestServer(self.app())) as client:
                status,r=await self.up(client,**data);self.assertEqual(status,200,r);self.assertTrue(r['saved']);self.assertIn('ВАЗ 2114',r['analysis']);self.assertIn('АКБ',r['analysis']);did=r['diagnosis'];self.assertEqual(r['limits']['text'],1)
                status,r=await self.up(client,**data);self.assertEqual(status,200,r);self.assertEqual(r['diagnosis'],did);self.assertEqual(r['limits']['text'],1)
                status,r=await self.up(client,**dict(data,symptoms='Другой симптом'));self.assertEqual(status,400,r)
                status,r=await self.up(client,**dict(data,operation='b'*32));self.assertEqual(status,200,r);self.assertEqual(r['limits']['text'],0)
                status,r=await self.up(client,**dict(data,operation='c'*32));self.assertEqual(status,400,r)
            external.assert_not_awaited()
        with m.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM diagnostics WHERE user_id=1').fetchone()[0],2)
    async def test_critical_and_mismatch_no_charge(self):
        async with TestClient(TestServer(self.app())) as client:
            status,r=await self.api(client,action='guide',car=1,symptoms='машина не заводится',asked=[]);self.assertEqual(status,200,r);self.assertIsNotNone(r['question'])
            status,r=await self.up(client,car=1,kind='text',symptoms='Потерял тормоза',external=False,operation='a'*32);self.assertEqual(status,200,r);self.assertTrue(r['critical']);self.assertFalse(r['saved'])
            status,r=await self.up(client,car=1,kind='text',symptoms='Toyota Camry не заводится',external=False,operation='b'*32);self.assertEqual(status,400,r)
            status,r=await self.up(client,uid=2,car=1,kind='text',symptoms='Шум',external=False,operation='c'*32);self.assertEqual(status,400,r)
            status,r=await self.up(client,auth=False,car=1,kind='text',symptoms='Шум',external=False,operation='d'*32);self.assertEqual(status,401,r)
        self.assertEqual(self.engine.limits(1)['limits']['text'],2)
    async def test_sound_real_measurement_and_invalid_file(self):
        payload=dict(car=1,kind='sound',symptoms='Свист при запуске',external=False,operation='d'*32)
        async with TestClient(TestServer(self.app())) as client:
            status,r=await self.up(client,file=b'not sound',**payload);self.assertEqual(status,400,r);self.assertEqual(self.engine.limits(1)['limits']['sound'],2)
            status,r=await self.up(client,file=self.wav(),**payload);self.assertEqual(status,200,r);self.assertIn('1200 Гц',r['analysis']);self.assertEqual(r['limits']['sound'],1)
        with m.db() as c:
            row=c.execute('SELECT media_path,media_type FROM diagnostics WHERE user_id=1').fetchone();self.assertEqual(tuple(row),('','sound'));self.assertEqual(c.execute('SELECT COUNT(*) FROM sound_features').fetchone()[0],1)
    async def test_photo_consent_and_outage(self):
        data=dict(car=1,kind='photo',symptoms='Фото приборной панели',external=False,operation='e'*32)
        async with TestClient(TestServer(self.app())) as client:
            status,r=await self.up(client,file=self.jpg(),**data);self.assertEqual(status,400,r)
            with patch.object(m,'analyze_with_groq',new_callable=AsyncMock,return_value=None):
                status,r=await self.up(client,file=self.jpg(),**dict(data,external=True));self.assertEqual(status,400,r)
            self.assertEqual(self.engine.limits(1)['limits']['photo'],2)
            panel=m.assistant_rules.render_panel('{"panel":true,"readable":true,"lights":[{"symbol":"oil","color":"red"}]}')
            with patch.object(m,'analyze_with_groq',new_callable=AsyncMock,return_value=panel) as spy:
                status,r=await self.up(client,file=self.jpg(),**dict(data,external=True));self.assertEqual(status,200,r);self.assertTrue(r['saved']);self.assertIn('Маслёнка',r['analysis']);self.assertEqual(r['limits']['photo'],1);self.assertTrue(spy.await_args.args[2].startswith('data:image/jpeg;base64,'))
    async def test_private_car_photo_and_pdf_book(self):
        today='2026-12-20'
        with m.db() as c:
            for n in range(17):c.execute('INSERT INTO service_records(user_id,car_id,title,details,date) VALUES(1,1,?,?,?)',(f'Замена масла {n}','Проверка',today))
            c.execute('INSERT INTO service_records(user_id,car_id,title,date) VALUES(2,2,?,?)',('OTHER_SECRET',today))
        async with TestClient(TestServer(self.app())) as client:
            status,r=await self.up(client,car=1,kind='car_photo',file=self.jpg());self.assertEqual(status,200,r);self.assertTrue(r['photo'].startswith('data:image/jpeg;base64,'));self.assertLess(len(r['photo']),350000)
            rbytes=base64.b64decode(r['photo'].split(',')[1]);im=Image.open(io.BytesIO(rbytes));self.assertFalse(im.getexif());self.assertLessEqual(max(im.size),768)
            status,r=await self.api(client,uid=2,action='car_photo',car=1);self.assertEqual(status,400,r)
            status,r=await self.api(client);self.assertEqual(status,200,r);self.assertTrue(r['cars'][0]['hasPhoto']);self.assertNotIn('data:image',str(r))
            status,r=await self.api(client,action='book',car=1,offset=0);self.assertEqual(status,200,r);self.assertEqual(len(r['records']),15);self.assertEqual(r['next'],15)
            status,r=await self.api(client,action='book',car=1,offset=15);self.assertEqual(status,200,r);self.assertEqual(len(r['records']),2)
            status,r=await self.api(client,action='report',car=1);self.assertEqual(status,200,r);pdf=base64.b64decode(r['pdf']);self.assertTrue(pdf.startswith(b'%PDF'));self.assertGreater(len(pdf),5000)
            status,r=await self.api(client,uid=2,action='report',car=1);self.assertEqual(status,400,r)
            status,r=await self.up(client,car=1,kind='remove_car_photo');self.assertEqual(status,200,r);self.assertIsNone(r['photo'])
    async def test_full_journal_authenticated_api_pages_and_search(self):
        with m.db() as c:
            for n in range(32):
                c.execute("INSERT INTO service_records(user_id,car_id,title,details,date) VALUES(1,1,?,?,?)",(f"Ремонт {n}","деталь","2026-12-20"))
            c.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(1,1,'Старая замена масла','2025-01-03')")
            c.execute("INSERT INTO service_records(user_id,car_id,title,date) VALUES(2,2,'OTHER_SECRET','2025-01-03')")
        async with TestClient(TestServer(self.app())) as client:
            code,r=await self.api(client,action='history_page',car=1);self.assertEqual(code,200,r);self.assertEqual(len(r['records']),15);self.assertIsNotNone(r['next'])
            code,r=await self.api(client,action='history_page',car=1,cursor=r['next']);self.assertEqual(code,200,r);self.assertEqual(len(r['records']),15)
            code,r=await self.api(client,action='history_page',car=1,query='МАСЛА');self.assertEqual(code,200,r);self.assertEqual([x['title'] for x in r['records']],['Старая замена масла'])
            code,r=await self.api(client,uid=2,action='history_page',car=1);self.assertEqual(code,400,r)
    async def test_upload_gate_rejects_bad_owner_and_cleans_failed_job(self):
        async with TestClient(TestServer(self.app())) as client:
            data=dict(car=1,kind='sound',symptoms='Свист',external=False,operation='a'*32)
            status,r=await self.up(client,uid=2,file=b'fake',**data);self.assertEqual(status,400,r)
            status,r=await self.up(client,file=b'fake',**data);self.assertEqual(status,400,r)
            status,r=await self.api(client);self.assertEqual(status,200,r)

if __name__=='__main__':unittest.main()
