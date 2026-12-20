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
import hashlib
import json
import shutil
import tarfile

APP = pathlib.Path(__file__).resolve().parent
ROOT = pathlib.Path(os.environ.get("AUTODOCTOR_DATA_DIR", "/data")).resolve()
DATA = ROOT / "autodoctor-state"
if not ROOT.is_dir() or not os.access(ROOT, os.W_OK):
    raise SystemExit("Persistent data directory unavailable; refusing to run.")
os.umask(0o077)
os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                  MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1", MALLOC_ARENA_MAX="2",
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
        # Generate the test image in a separate process to avoid counting the
        # artificial image generator against the bot’s real decoding memory.
        image = pathlib.Path(temp)/"synthetic.jpg"
        subprocess.run([sys.executable,"-c", "from PIL import Image; import sys; Image.new('RGB',(3200,2500),(45,60,80)).save(sys.argv[1],'JPEG')", str(image)], check=True, timeout=60, env=env)
        env["STAGING_IMAGE"] = str(image)
        commands = [
            [sys.executable, "-m", "unittest", "-q", "test_bot"],
            [sys.executable, "-c", (
                "import os,resource,tempfile; from pathlib import Path; "
                "import main; from media_tools import preview; "
                "p=Path(os.environ['STAGING_IMAGE']); "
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

marker = ROOT / ".migration-ready"
if not marker.is_file():
    print("Staged: no production token or user data needed.", flush=True)
    ok = staging_test()
    if not ok:
        print("Tests did not pass; automatic production start disabled.", flush=True)
        while True:
            time.sleep(60)
    # A probe may survive restarts; it contains no user data.
    (ROOT/".stage-passed").write_text("ok-v2\n", encoding="utf-8")
    print("Waiting for verified migration. Telegram is not being polled.", flush=True)
    while not marker.is_file():
        time.sleep(10)

# Only import the owner-approved archive after its SHA256 is checked. Never
# overwrite an existing production state on a restart or redeploy.
def verify_databases(directory):
    for name, tables in (
        ("autodoctor.db", {"cars","diagnostics","service_records","personal_limits","subscriptions","passes"}),
        ("autodoctor.db.payments.db", {"subscriptions","passes"}),
    ):
        p = directory/name
        if not p.is_file():
            raise SystemExit("Required migration database missing.")
        with sqlite3.connect(p.as_uri()+"?mode=ro", uri=True) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise SystemExit("Migration database integrity check failed.")
            actual={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not tables.issubset(actual):
                raise SystemExit("Required database tables missing.")
            if name == "autodoctor.db":
                counts={table:db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                        for table in sorted(tables)}
                print("Verified DB rows:", counts, flush=True)
    if not (directory/"autodoctor_media").is_dir():
        raise SystemExit("Required media directory missing.")

def load_config(directory):
    p=directory/"private-config.json"
    if not p.is_file() or p.is_symlink():
        raise SystemExit("Private configuration missing.")
    p.chmod(0o600)
    try:
        config=json.loads(p.read_text(encoding="utf-8"))
        allowed={"BOT_TOKEN","GROQ_API_KEY","ADMIN_TELEGRAM_ID","PLUS_STARS","VISION_MODEL"}
        required=allowed-{"VISION_MODEL"}
        if not isinstance(config,dict) or not required.issubset(config) or not set(config).issubset(allowed) or not all(isinstance(v,str) and v for v in config.values()):
            raise ValueError()
        if not re.fullmatch(r"[1-9][0-9]{0,15}", config["ADMIN_TELEGRAM_ID"]) or config["PLUS_STARS"]!="99":
            raise ValueError()
    except (ValueError,TypeError,OSError):
        raise SystemExit("Private configuration validation failed.") from None
    return config

if not DATA.exists():
    archive=ROOT/"autodoctor-migration.tar.gz"
    digest_file=ROOT/"autodoctor-migration.sha256"
    if not archive.is_file() or not digest_file.is_file():
        raise SystemExit("Migration archive or checksum missing.")
    archive.chmod(0o600)
    digest=digest_file.read_text().strip()
    with archive.open("rb") as source:
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or hashlib.file_digest(source,"sha256").hexdigest()!=digest:
            raise SystemExit("Migration archive checksum mismatch.")
    with tempfile.TemporaryDirectory(prefix=".migration-",dir=ROOT) as temp:
        temp=pathlib.Path(temp); temp.chmod(0o700)
        with tarfile.open(archive, "r:gz") as tar:
            members=tar.getmembers()
            allowed={"autodoctor.db","autodoctor.db.payments.db","autodoctor_media","private-config.json"}
            for m in members:
                path=pathlib.PurePosixPath(m.name)
                if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] not in allowed or not (m.isfile() or m.isdir()):
                    raise SystemExit("Unexpected migration archive member.")
            if sum(m.size for m in members)>2_000_000_000:
                raise SystemExit("Migration archive exceeds safe size.")
            tar.extractall(temp,members=members,filter="data")
        verify_databases(temp)
        load_config(temp)
        for p in temp.rglob("*"):
            p.chmod(0o700 if p.is_dir() else 0o600)
        temp.rename(DATA)
    print("Migration archive checksum verified; complete private state imported.",flush=True)

DATA.chmod(0o700)
verify_databases(DATA)
os.environ.update(load_config(DATA))
# Refuse to silently initialize a fresh database or disable user subscriptions.
if not os.environ.get("BOT_TOKEN"):
    raise SystemExit("Set the existing BOT_TOKEN as a secret.")
if not re.fullmatch(r"[1-9][0-9]{0,15}", os.environ.get("ADMIN_TELEGRAM_ID", "")):
    raise SystemExit("Set the current administrator ID.")
if os.environ.get("PLUS_STARS") != "99":
    raise SystemExit("Expected existing PRO price 99.")
from deploy_backup import backup_before_release
try:
    backup_before_release(DATA)
except Exception:
    raise SystemExit("PREDEPLOY_BACKUP_FAILED: startup aborted to preserve existing data.") from None
print("PREDEPLOY_BACKUP_OK: both databases verified.", flush=True)
os.chdir(DATA)
os.environ.update(DB_PATH="autodoctor.db", MEDIA_DIR="autodoctor_media")
print("Data and settings checks passed; starting bot.", flush=True)
os.execv(sys.executable, [sys.executable, "-u", str(APP/"main.py")])
