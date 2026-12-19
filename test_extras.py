"""Pure storage tests: can run without Telegram SDK or live data."""
import sqlite3
import unittest
import extras as e


class ExtraStorageTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(":memory:")
        self.conn.row_factory=sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.conn.close)
        self.conn.executescript("""
            CREATE TABLE cars(id INTEGER PRIMARY KEY,user_id INTEGER,mileage TEXT,name TEXT);
            CREATE TABLE diagnostics(id INTEGER PRIMARY KEY,user_id INTEGER,car_id INTEGER REFERENCES cars(id) ON DELETE CASCADE);
            CREATE TABLE visitors(uid INTEGER PRIMARY KEY);
            INSERT INTO cars VALUES(1,1,'1000','My car'),(2,2,'1000','Other car');
            INSERT INTO diagnostics VALUES(1,1,1),(2,2,2);
            INSERT INTO visitors VALUES(1),(2);
        """)
        e.init(self.conn)

    def test_fill_cycle(self):
        c=self.conn
        for line in ("1000 40 2000 RUB полный","1200 15 20 EUR частично","1500 35 1750 RUB полный"):
            self.assertEqual(e.add_fuel(c,1,1,e.parse_fuel(line)),"ok")
        info=e.fuel_summary(c,1,1)
        self.assertEqual(info["count"],3)
        self.assertAlmostEqual(info["consumption"],10)
        self.assertEqual(dict(info["costs"]),{"EUR":2000,"RUB":375000})
        self.assertEqual(info["ml"],90000)
        self.assertEqual(c.execute("SELECT mileage FROM cars WHERE id=1").fetchone()[0],"1500")
        self.assertIsNone(e.fuel_summary(c,2,1))
        self.assertEqual(e.add_fuel(c,1,2,e.parse_fuel("1500 1 1 RUB полный")),"missing")
        self.assertEqual(e.add_fuel(c,1,1,e.parse_fuel("1499 2 10 RUB частично")),"odometer")
        self.assertFalse(e.delete_last_fuel(c,2,1,3))
        self.assertFalse(e.delete_last_fuel(c,1,1,2))
        self.assertTrue(e.delete_last_fuel(c,1,1,3))
        self.assertIsNone(e.fuel_summary(c,1,1)["consumption"])

    def test_parse_precision_and_validation(self):
        self.assertEqual(e.parse_fuel("0 10,250 120,35 EUR частично"),(0,10250,12035,"EUR",0))
        for value in ("100 0 1 RUB полный","-1 20 1 RUB полный","100 10 -1 RUB полный","100 10 5 BTC полный","100 10.1234 1 RUB полный"):
            self.assertRaises(ValueError,e.parse_fuel,value)
        self.assertEqual(e.parse_estimate("RUB 10000-14000 5000-7000"),("RUB",(1000000,1400000),(500000,700000)))
        self.assertEqual(e.parse_estimate("EUR 30,50 10"),("EUR",(3050,3050),(1000,1000)))
        self.assertRaises(ValueError,e.parse_estimate,"EUR 8-2 1")

    def test_feedback_and_car_delete(self):
        c=self.conn
        # The real cars table also has a user-visible name/make/model.
        c.execute("ALTER TABLE cars ADD COLUMN make TEXT")
        c.execute("ALTER TABLE cars ADD COLUMN model TEXT")
        self.assertFalse(e.set_feedback(c,2,1,"fixed"))
        self.assertTrue(e.set_feedback(c,1,1,"fixed","Replaced part"))
        self.assertEqual(e.feedback(c,1,1)["note"],"Replaced part")
        self.assertIsNone(e.feedback(c,2,1))
        e.add_fuel(c,1,1,e.parse_fuel("1000 30 2000 RUB полный"))
        c.execute("DELETE FROM cars WHERE id=1")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM repair_feedback").fetchone()[0],0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM fuel_records").fetchone()[0],0)

    def test_referrals_once_and_capped(self):
        c=self.conn
        code=e.account(c,1)["code"]
        link="/start ref_"+code
        self.assertFalse(e.register_visitor(c,1,link))
        self.assertFalse(e.register_visitor(c,2,link))
        self.assertTrue(e.register_visitor(c,3,link))
        self.assertFalse(e.register_visitor(c,3,link))
        self.assertEqual(e.bonus_balance(c,1),0)
        self.assertTrue(e.grant_referral(c,3))
        self.assertFalse(e.grant_referral(c,3))
        self.assertEqual(e.bonus_balance(c,1),3)
        self.assertTrue(e.spend_bonus(c,1))
        self.assertEqual(e.bonus_balance(c,1),2)
        for i in range(4,4+e.MAX_REWARDS):
            self.assertTrue(e.register_visitor(c,i,link))
            e.grant_referral(c,i)
        self.assertEqual(e.account(c,1)["earned"],e.MAX_REWARDS)
        self.assertEqual(e.bonus_balance(c,1),e.MAX_REWARDS*e.REWARD-1)
        self.assertFalse(e.spend_bonus(c,999))

    def test_news_consent_snapshot_and_recheck(self):
        c=self.conn
        e.opt_news(c,1,True)
        e.opt_news(c,2,False)
        self.assertEqual(e.create_broadcast(c,9,"hello",max_count=0),-1)
        self.assertEqual(e.news_count(c),1)
        job=e.create_broadcast(c,9,"hello",max_count=1)
        self.assertGreater(job,0)
        self.assertIsNone(e.create_broadcast(c,9,"next"))
        self.assertIsNone(e.next_delivery(c,2))
        self.assertEqual(e.next_delivery(c,9)["uid"],1)
        e.opt_news(c,1,False)
        self.assertFalse(e.claim_delivery(c,9,job,1))
        self.assertIsNone(e.next_delivery(c,9))
        row,counts=e.broadcast_stats(c,9)[0]
        self.assertEqual(row["status"],"done")
        self.assertEqual(counts,{"skipped":1})

    def test_news_crash_no_duplicate_and_cancel(self):
        c=self.conn
        e.opt_news(c,1,True)
        e.opt_news(c,2,True)
        job=e.create_broadcast(c,9,"message")
        self.assertTrue(e.claim_delivery(c,9,job,1))
        e.init(c)
        self.assertEqual(e.next_delivery(c,9)["uid"],2)
        self.assertFalse(e.cancel_broadcast(c,1,job))
        self.assertTrue(e.cancel_broadcast(c,9,job))
        self.assertIsNone(e.next_delivery(c,9))
        row,counts=e.broadcast_stats(c,9)[0]
        self.assertEqual(row["status"],"canceled")
        self.assertEqual(counts,{"skipped":1,"unknown":1})


if __name__=="__main__":
    unittest.main()
