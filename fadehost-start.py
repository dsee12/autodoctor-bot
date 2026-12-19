"""Staged launcher for a single low-memory host. Never poll before cutover."""
import os
import pathlib
import tempfile
import re
import sqlite3
import time
import subprocess
import sys
import resource

APP = pathlib.Path(__file__).resolve().parent
DATA = pathlib.Path(os.environ.get("AUTODOCTOR_DATA_DIR", "/data")).resolve()
if not DATA.is_dir() or not os.access(DATA, os.W_OK):
    raise SystemExit("Persistent data directory unavailable; refusing to run.")
os.umask(0o077)
os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                  MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1",
                  AUTODOCTOR_MEDIA_SLOTS="1",
                  AUTODOCTOR_MAX_IMAGE_PIXELS="8000000")

def staging_test():
    """Run standard tests and a synthetic high-resolution photo without secrets."""
    with tempfile.TemporaryDirectory(prefix="autodoctor-test-") as temp:
        env = dict(os.environ, DB_PATH=str(pathlib.Path(temp)/"qa.db"),
                   MEDIA_DIR=str(pathlib.Path(temp)/"qa_media"), PYTHONDONTWRITEBYTECODE="1")
        for key in ("BOT_TOKEN", "TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN",
                    "GROQ_API_KEY", "ADMIN_TELEGRAM_ID", "PLUS_STARS"):
            env.pop(key, None)
        commands = [
            [sys.executable, "-m", "unittest", "-q", "test_bot"],
            [sys.executable, "-c", (
                "import os,resource,tempfile; from pathlib import Path; "
                "import main; from PIL import Image; from media_tools import preview; "
                "p=Path(os.environ['MEDIA_DIR'])/'synthetic.jpg'; "
                "Image.new('RGB',(3200,2500),(45,60,80)).save(p,'JPEG'); "
                "assert preview(p).startswith('data:image/jpeg;base64,'); "
                "print('Synthetic photo peak RSS KiB:',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)"
            )]
        ]
        for command in commands:
            try:
                result = subprocess.run(command, cwd=APP, env=env, timeout=120)
            except subprocess.TimeoutExpired:
                print("STAGING_TEST_FAILED: timeout", flush=True)
                return False
            if result.returncode:
                print("STAGING_TEST_FAILED: exit", result.returncode, flush=True)
                return False
        print("STAGING_TEST_PASS; largest subprocess RSS KiB:",
              resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss, flush=True)
        return True

marker = DATA / ".migration-ready"
if not marker.is_file():
    print("Staged: no production token or user data needed.", flush=True)
    ok = staging_test()
    if not ok:
        print("Tests did not pass; automatic production start disabled.", flush=True)
        while True:
            time.sleep(60)
    # A probe may survive restarts; it contains no user data.
    (DATA/".stage-passed").write_text("ok\n", encoding="utf-8")
    print("Waiting for verified migration. Telegram is not being polled.", flush=True)
    while not marker.is_file():
        time.sleep(10)

# Refuse to silently initialize a fresh database or disable user subscriptions.
if not os.environ.get("BOT_TOKEN"):
    raise SystemExit("Set the existing BOT_TOKEN as a secret.")
if not re.fullmatch(r"[1-9][0-9]{0,15}", os.environ.get("ADMIN_TELEGRAM_ID", "")):
    raise SystemExit("Set the current administrator ID.")
if os.environ.get("PLUS_STARS") != "99":
    raise SystemExit("Expected existing PRO price 99.")
for name, tables in (
    ("autodoctor.db", {"cars","diagnostics","service_records","personal_limits","subscriptions","passes"}),
    ("autodoctor.db.payments.db", {"subscriptions","passes"}),
):
    p = DATA/name
    if not p.is_file():
        raise SystemExit("Required migration database missing.")
    with sqlite3.connect(p.as_uri()+"?mode=ro", uri=True) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SystemExit("Migration database integrity check failed.")
        actual={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables.issubset(actual):
            raise SystemExit("Required database tables missing.")
if not (DATA/"autodoctor_media").is_dir():
    raise SystemExit("Required media directory missing.")
os.chdir(DATA)
os.environ.update(DB_PATH="autodoctor.db", MEDIA_DIR="autodoctor_media")
print("Data and settings checks passed; starting bot.", flush=True)
os.execv(sys.executable, [sys.executable, "-u", str(APP/"main.py")])
