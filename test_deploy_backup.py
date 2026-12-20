import os
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from deploy_backup import DATABASES, backup_before_release, RELEASE

class ReleaseBackup(unittest.TestCase):
    def test_backup_copies_committed_wal_and_does_not_replace_snapshot(self):
        with tempfile.TemporaryDirectory() as raw:
            root=pathlib.Path(raw)
            conns=[]
            try:
                for name in DATABASES:
                    c=sqlite3.connect(root/name)
                    c.execute("PRAGMA journal_mode=WAL")
                    c.execute("PRAGMA wal_autocheckpoint=0")
                    c.execute("CREATE TABLE example(id INTEGER)")
                    c.execute("INSERT INTO example VALUES(100)")
                    c.commit();conns.append(c)
                snapshot=backup_before_release(root)
                self.assertEqual(snapshot.stat().st_mode & 0o777,0o700)
                for name in DATABASES:
                    with closing(sqlite3.connect(snapshot/name)) as c:
                        self.assertEqual(c.execute("SELECT id FROM example").fetchall(),[(100,)])
                        self.assertEqual((snapshot/name).stat().st_mode & 0o777,0o600)
                conns[0].execute("INSERT INTO example VALUES(200)");conns[0].commit()
                self.assertEqual(backup_before_release(root),snapshot)
                with closing(sqlite3.connect(snapshot/DATABASES[0])) as c:
                    self.assertEqual(c.execute("SELECT id FROM example").fetchall(),[(100,)])
                with closing(sqlite3.connect(root/DATABASES[0])) as c:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM example").fetchone()[0],2)
            finally:
                for c in conns:c.close()
    def test_missing_source_stops_before_publishing(self):
        with tempfile.TemporaryDirectory() as raw:
            root=pathlib.Path(raw)
            with closing(sqlite3.connect(root/DATABASES[0])) as c:
                c.execute("CREATE TABLE sample(id INTEGER)");c.commit()
            with self.assertRaises(RuntimeError):backup_before_release(root)
            self.assertFalse((root/(".predeploy-"+RELEASE)).exists())
    def test_corrupt_previous_snapshot_stops(self):
        with tempfile.TemporaryDirectory() as raw:
            root=pathlib.Path(raw)
            target=root/(".predeploy-"+RELEASE);target.mkdir()
            (target/DATABASES[0]).write_bytes(b"corrupt")
            with self.assertRaises((RuntimeError,sqlite3.Error)):backup_before_release(root)

if __name__=="__main__":unittest.main()
