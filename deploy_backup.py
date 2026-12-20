"""One-time, private SQLite backup performed before the release migrates data."""
import os
import pathlib
import shutil
import sqlite3
import tempfile
from contextlib import closing

DATABASES = ("autodoctor.db", "autodoctor.db.payments.db")
RELEASE = "20261220-acoustic-499d33b"


def checked(path):
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("Backup file missing or invalid.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=15)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Backup integrity check failed.")


def backup_before_release(data):
    """Make an atomic, bounded local backup. Never replace a prior snapshot."""
    data = pathlib.Path(data).resolve()
    target = data / (".predeploy-" + RELEASE)
    if target.exists() or target.is_symlink():
        if target.is_symlink() or not target.is_dir():
            raise RuntimeError("Unexpected predeploy backup directory.")
        for name in DATABASES:
            checked(target / name)
        return target
    total = 0
    for name in DATABASES:
        src = data / name
        checked(src)
        total += src.stat().st_size
        wal = src.with_name(src.name + "-wal")
        if wal.exists():
            total += wal.stat().st_size
    if shutil.disk_usage(data).free < 2 * total + 8 * 1024 * 1024:
        raise RuntimeError("Not enough disk space for predeploy backup.")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=".predeploy-tmp-", dir=data))
    try:
        tmp.chmod(0o700)
        for name in DATABASES:
            src, dst = data / name, tmp / name
            with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True, timeout=15)) as original:
                with closing(sqlite3.connect(dst, timeout=15)) as copy:
                    original.backup(copy, pages=128, sleep=.05)
                    copy.execute("PRAGMA journal_mode=DELETE")
                    copy.commit()
            dst.chmod(0o600)
            checked(dst)
            with dst.open("rb") as f:
                os.fsync(f.fileno())
        # The host runs a single launcher. Refuse to overwrite any existing
        # snapshot, and publish the directory only after both databases pass.
        if target.exists() or target.is_symlink():
            raise RuntimeError("Backup destination already exists.")
        tmp.rename(target)
        fd = os.open(data, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return target
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
