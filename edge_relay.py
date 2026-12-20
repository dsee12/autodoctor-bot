"""Outbound-only AutoDoctor application message transport.
Only two fixed local operations; no arbitrary URL, port, headers, shell or file paths.
A broken connection never stops the Telegram poller. Raw uploads are temporary.
"""
import asyncio
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
import miniapp

LOG = logging.getLogger(__name__)
API_MAX = 16384
MEDIA_MAX = 20 * 1024 * 1024 + 65536
RESPONSE_MAX = 2 * 1024 * 1024
CHUNK = 256 * 1024
DEFAULT_ORIGIN = "https://autodoctor-garage.dagenmag.workers.dev"
ID = re.compile(r"[0-9a-f]{32}\Z")
BOUNDARY = re.compile(r'multipart/form-data;\s*boundary=(?:"[-a-zA-Z0-9_\'()+,./:=? ]{1,100}"|[-a-zA-Z0-9_\'()+,./:=?]{1,100})\Z', re.I)


def settings():
    key = os.getenv("AUTODOCTOR_RELAY_KEY", "")
    if not re.fullmatch(r"[a-f0-9]{64}", key):
        return None
    origin = os.getenv("AUTODOCTOR_EDGE_URL", DEFAULT_ORIGIN).rstrip("/")
    try:
        split = urlsplit(origin)
        if (split.scheme != "https" or not split.hostname or
            not split.hostname.endswith(".workers.dev") or split.port or
            split.username or split.password or split.path or split.query or split.fragment):
            return None
    except ValueError:
        return None
    return origin, key


class Connection:
    def __init__(self, token, session, ws, port, directory):
        self.token, self.session, self.ws = token, session, ws
        self.local = "http://127.0.0.1:" + str(port)
        self.directory = Path(directory)
        self.uploads = {}
        self.tasks = {}
        self.send_lock = asyncio.Lock()

    async def send(self, value):
        async with self.send_lock:
            await self.ws.send_str(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

    async def result(self, ident, status, message):
        body = json.dumps({"error": message}, ensure_ascii=False, separators=(",", ":"))
        await self.send({"id": ident, "type": "result", "status": status, "body": body})

    async def local_result(self, ident, kind, body, headers=None):
        # The local API still independently verifies Telegram signature and ownership;
        # quotas, safety checks, transactional idempotency are unchanged.
        try:
            timeout = aiohttp.ClientTimeout(total=70 if kind == "upload" else 24)
            async with self.session.post(self.local + ("/app/api" if kind == "api" else "/app/upload"),
                                         data=body, headers=headers, timeout=timeout,
                                         allow_redirects=False) as resp:
                parts, length = [], 0
                async for part in resp.content.iter_chunked(65536):
                    length += len(part)
                    if length > RESPONSE_MAX:
                        raise ValueError("response")
                    parts.append(part)
                raw = b"".join(parts).decode("utf-8")
                json.loads(raw)
                await self.send({"id": ident, "type": "result", "status": resp.status, "body": raw})
        except asyncio.CancelledError:
            raise
        except Exception:
            try:
                await self.result(ident, 503, "Гараж временно недоступен. Повтори тот же запрос.")
            except Exception:
                pass

    def track(self, ident, coro, cleanup=None):
        task = asyncio.create_task(coro)
        self.tasks[ident] = task
        def done(t):
            self.tasks.pop(ident, None)
            if cleanup:
                cleanup()
            if not t.cancelled():
                t.exception()
        task.add_done_callback(done)

    def discard(self, ident):
        data = self.uploads.pop(ident, None)
        if data:
            data["file"].close()
            data["path"].unlink(missing_ok=True)

    def busy(self, kind):
        if kind == "upload":
            # "upload" files being received plus already running upload tasks.
            return bool(self.uploads) or any(t.get_name() == "ad-upload" for t in self.tasks.values())
        return any(t.get_name() == "ad-api" for t in self.tasks.values())

    async def message(self, raw):
        if not isinstance(raw, str) or len(raw) > API_MAX * 3:
            return
        try:
            msg = json.loads(raw)
        except (ValueError, TypeError):
            return
        if not isinstance(msg, dict) or not isinstance(msg.get("id"), str) or not ID.fullmatch(msg["id"]):
            return
        ident, kind = msg["id"], msg.get("type")
        if kind == "cancel":
            # Don't cancel an already started database operation. The local API
            # completes its transaction and deduplicates any retry.
            self.discard(ident)
            return
        if kind == "api":
            if ident in self.tasks or ident in self.uploads or self.busy("api"):
                return await self.result(ident, 429, "Сервер занят.")
            body = msg.get("body")
            if not isinstance(body, str) or len(body.encode("utf-8")) > API_MAX:
                return await self.result(ident, 413, "Слишком длинный запрос.")
            try:
                value = json.loads(body)
                if not isinstance(value, dict):raise ValueError()
                miniapp.validate_init_data(value.get("initData"), self.token)
            except (TypeError, ValueError, UnicodeError):
                return await self.result(ident, 401, "Открой приложение заново через Telegram.")
            self.track(ident, self.local_result(ident, "api", body.encode(), {"Content-Type": "application/json"}))
            self.tasks[ident].set_name("ad-api")
        elif kind == "upload_start":
            if ident in self.tasks or self.busy("upload"):
                return await self.result(ident, 429, "Сервер занят.")
            content, init, length = msg.get("contentType"), msg.get("initData"), msg.get("length")
            if not isinstance(content, str) or not BOUNDARY.fullmatch(content) or (length is not None and (type(length) is not int or not 1 <= length <= MEDIA_MAX)):
                return await self.result(ident, 400, "Неверный формат.")
            try:
                miniapp.validate_init_data(init, self.token)
            except (TypeError, ValueError, UnicodeError):
                return await self.result(ident, 401, "Открой приложение заново через Telegram.")
            fd, name = tempfile.mkstemp(prefix="relay-", dir=self.directory)
            self.uploads[ident] = {"file": os.fdopen(fd, "wb"), "path": Path(name),
                                   "seq": 0, "total": 0, "length": length, "init": init, "content": content}
            await self.send({"id": ident, "type": "ack"})
        elif kind == "upload_end":
            data = self.uploads.get(ident)
            if data is None:
                return await self.result(ident, 400, "Загрузка прервана.")
            if (type(msg.get("seq")) is not int or type(msg.get("total")) is not int or
                msg["seq"] != data["seq"] or msg["total"] != data["total"] or
                not data["total"] or (data["length"] is not None and data["length"] != data["total"])):
                self.discard(ident)
                return await self.result(ident, 400, "Загрузка прервана.")
            self.uploads.pop(ident)
            data["file"].close()
            async def submit():
                with data["path"].open("rb") as f:
                    await self.local_result(ident, "upload", f, {"Content-Type": data["content"],
                                             "X-Telegram-Init-Data": data["init"]})
            self.track(ident, submit(), lambda: data["path"].unlink(missing_ok=True))
            self.tasks[ident].set_name("ad-upload")

    async def binary(self, raw):
        if not isinstance(raw, bytes) or len(raw) <= 36 or len(raw) > CHUNK + 36:
            return
        try:
            ident = raw[:32].decode("ascii")
        except UnicodeError:
            return
        if not ID.fullmatch(ident):
            return
        data = self.uploads.get(ident)
        if not data:
            return await self.result(ident, 400, "Загрузка прервана.")
        seq = int.from_bytes(raw[32:36], "big")
        body = memoryview(raw)[36:]
        if seq != data["seq"] or data["total"] + len(body) > MEDIA_MAX:
            self.discard(ident)
            return await self.result(ident, 413, "Файл слишком большой или загрузка прервана.")
        try:
            data["file"].write(body)
        except OSError:
            self.discard(ident)
            return await self.result(ident, 503, "Не удалось принять файл.")
        data["total"] += len(body)
        data["seq"] += 1
        await self.send({"id": ident, "type": "chunk", "seq": seq})

    async def run(self):
        try:
            async for msg in self.ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    await self.message(msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    await self.binary(msg.data)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
        finally:
            for ident in list(self.uploads):
                self.discard(ident)
            # If a response was lost, let already started local work finish as
            # appropriate; Mini App idempotency handles replay.
            if self.tasks:
                await asyncio.gather(*list(self.tasks.values()), return_exceptions=True)


async def serve(token, port, origin, key, ready, *, delay=2):
    timeout = aiohttp.ClientTimeout(total=20, connect=10)
    pause = delay
    with tempfile.TemporaryDirectory(prefix="ad-edge-") as directory:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            while True:
                try:
                    async with session.ws_connect(origin + "/bridge/connect",
                                                  headers={"Authorization": "Bearer " + key},
                                                  heartbeat=25, max_msg_size=CHUNK+API_MAX*3,
                                                  compress=0, autoclose=True) as ws:
                        pause = delay
                        ready(True)
                        LOG.info("Защищённое соединение гаража установлено.")
                        await Connection(token, session, ws, port, directory).run()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    LOG.warning("Соединение гаража временно недоступно; Telegram продолжает работать.")
                finally:
                    ready(False)
                await asyncio.sleep(pause)
                pause = min(60, pause*2)


async def local_server(token, db_factory, car_limit, diagnostics):
    runner = web.AppRunner(miniapp.make_app(token, db_factory, car_limit, diagnostics),
                           access_log=None, shutdown_timeout=5)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
    except BaseException:
        await runner.cleanup()
        raise
    return runner, port
