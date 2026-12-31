"""Колектор поведінки — окремий процес Mozok (AH-182): `python -m aihome_cc.collector_proc`.

Процес крутить наявний двигун (engines/collector_engine.py) і нічого не знає про решту ядра. Зв'язок — іменований
канал Windows: порт не відкривається, під'єднатись може лише той, хто знає ключ (похідний від токена API ядра).
Одне з'єднання — один запит: status | pause | settings | reload | stop.

Ядро впало чи перезапускається — процес збирає далі, а нове ядро знаходить його за каналом. Mozok закрили —
процес закриває зв'язка оболонки (Job Object). Вдруге не стартує: базу тримає м'ютекс; зайнято — код виходу BUSY.

Перед стартом — repair(): що лишилось недописаним, якщо попередній процес зник посеред запису.
"""
from __future__ import annotations
import asyncio
import datetime
import glob
import gzip
import hashlib
import json
import logging
import multiprocessing.connection as mpc
import os
import pathlib
import sys
import threading
import time

from . import OWNER_KEY, paths

BUSY = 3
STOP_WAIT = 3.0
_HERE = pathlib.Path(__file__).resolve()


FAMILY = "AF_PIPE" if os.name == "nt" else "AF_UNIX"


def address() -> str:
    if os.name != "nt":
        path = str(paths.STATE / "collector.sock")
        if len(os.fsencode(path)) < 100:             # довша адреса в ядро Linux не влазить — тоді канал без файла
            return path
        return "\0mozok-collector-" + hashlib.sha256(str(paths.DATA).encode("utf-8")).hexdigest()[:16]
    return r"\\.\pipe\mozok-collector-" + hashlib.sha256(str(paths.DATA).lower().encode("utf-8")).hexdigest()[:16]


def authkey() -> bytes:
    """Ключ каналу. З оболонкою в нього входить ключ власника (AH-253): токена з файлу не досить, щоб говорити
    з колектором напряму, повз ядро."""
    return hashlib.sha256(b"mozok-collector:" + (paths.STATE / "api_token").read_bytes().strip()
                          + OWNER_KEY.encode("utf-8")).digest()


def fingerprint() -> str:
    """Який код працює: після оновлення ядро перезапустить процес, запущений зі старих файлів.
    Інтерпретатор не входить: ядро працює під pythonw, процес — під python."""
    out = []
    for p in (_HERE, _HERE.with_name("engines") / "collector_engine.py", paths.house("behavior", "collector.py")):
        try:
            out.append(str(p.stat().st_mtime_ns))
        except OSError:
            out.append("-")
    return hashlib.sha256("|".join(out).encode("utf-8")).hexdigest()[:16]


def call(req: dict, timeout: float = 8.0) -> dict | None:
    """Запит до процесу; None — не відповів. Окремий потік: рукостискання каналу саме таймауту не має."""
    box: list = []

    def go():
        try:
            with mpc.Client(address(), family=FAMILY, authkey=authkey()) as c:
                c.send_bytes(json.dumps(req).encode("utf-8"))
                if c.poll(timeout):
                    box.append(json.loads(c.recv_bytes()))
        except (OSError, EOFError, ValueError, mpc.AuthenticationError):
            pass
    t = threading.Thread(target=go, daemon=True, name="collector-call")
    t.start()
    t.join(timeout + 1)
    return box[0] if box else None


def listen():
    """Відкрити канал. Кличе лише той, хто вже тримає замок бази: файл каналу від загиблого процесу можна прибрати."""
    at = address()
    if os.name != "nt" and not at.startswith("\0"):
        pathlib.Path(at).unlink(missing_ok=True)
    out = mpc.Listener(at, family=FAMILY, authkey=authkey())
    if os.name != "nt" and not at.startswith("\0"):
        os.chmod(at, 0o600)
    return out


# ---- цілість файлів після падіння ----
def _same(gz: str, plain: str) -> bool | None:
    """True — архів повний і містить усе з файла; False — архів обірваний; None — цілий, але інший."""
    try:
        with gzip.open(gz, "rb") as a, open(plain, "rb") as b:
            same = True
            while True:
                x = a.read(1 << 20)
                if same and x != b.read(len(x) or 1):
                    same = False                 # дочитати до кінця: чи цілий архів
                if not x:
                    return True if same else None
    except (OSError, EOFError, gzip.zlib.error):
        return False


def repair(store_dir: str, log, today: str | None = None) -> int:
    """Прибрати сліди обриву: хвіст недописаного рядка (зберігається окремо) і недороблений архів дня."""
    today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    fixed = 0
    for fp in sorted(glob.glob(os.path.join(store_dir, "events-*.jsonl"))):
        with open(fp, "rb+") as f:
            size = f.seek(0, 2)
            back = min(size, 1 << 20)
            f.seek(size - back)
            tail = f.read(back)
            cut = tail.rfind(b"\n") + 1
            if tail and cut < len(tail) and (cut or back == size):
                torn = tail[cut:]
                with open(os.path.join(store_dir, "torn.log"), "ab") as t:
                    t.write(os.path.basename(fp).encode() + b"\t" + torn + b"\n")
                f.truncate(size - len(torn))
                log.info("колектор: %s — недописаний рядок (%d байт) прибрано", os.path.basename(fp), len(torn))
                fixed += 1
        day = os.path.basename(fp)[len("events-"):-len(".jsonl")]
        gz = fp + ".gz"
        if day < today and os.path.exists(gz):   # файл стискали, коли процес зник
            state = _same(gz, fp)
            if state is None:
                log.warning("колектор: %s і його архів різні — не чіпаю обидва", os.path.basename(fp))
                continue
            if state is False:
                tmp = gz + ".tmp"
                with open(fp, "rb") as src, gzip.open(tmp, "wb") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
                if _same(tmp, fp) is not True:
                    os.remove(tmp)
                    continue
                os.replace(tmp, gz)
            os.remove(fp)                        # архів щойно перевірено: містить те саме
            log.info("колектор: архів за %s доведено до кінця", day)
            fixed += 1
    return fixed


# ---- сам процес ----
class ChildFacade:
    """Те, що двигунові потрібно від ядра: куди класти свій стан."""

    def __init__(self):
        self.state: dict = {}
        self.busy = False

    def update_engine(self, _name: str, patch: dict) -> None:
        self.busy = self.busy or patch.get("health") == "standby"
        self.state = {**self.state, **patch}


class Child:
    def __init__(self, log):
        from .engines.collector_engine import CollectorEngine
        self.log, self.facade = log, ChildFacade()
        self.engine = CollectorEngine(self.facade, log)
        self.started = self.beat = time.time()
        self.fp = fingerprint()
        self.loop = self.stop = None

    def handle(self, req: dict) -> dict:
        op = req.get("op")
        if op == "status":
            return {"ok": True, "pid": os.getpid(), "started": self.started, "beat": self.beat, "fp": self.fp, "engine": self.facade.state}
        if op == "pause":
            self.engine.set_pause(bool(req.get("on")), str(req.get("by") or ""))
        elif op == "settings":
            self.engine.apply_settings(req.get("values") or {}, save=False)     # файл уже записало ядро
        elif op == "reload":
            return {"ok": True, "count": self.engine.reload_semantics()}
        elif op == "stop":
            self.loop.call_soon_threadsafe(self.stop.set)
        else:
            return {"ok": False, "error": "op"}
        return {"ok": True}

    def serve(self, listener) -> None:
        while True:
            try:
                with listener.accept() as c:
                    if c.poll(5):
                        try:
                            out = self.handle(json.loads(c.recv_bytes()))
                        except Exception as e:       # noqa: BLE001 — запит не має валити збір
                            self.log.warning("колектор: запит не виконано: %r", e)
                            out = {"ok": False, "error": repr(e)[:200]}
                        c.send_bytes(json.dumps(out).encode("utf-8"))
            except (OSError, EOFError, ValueError, mpc.AuthenticationError):
                time.sleep(0.05)

    async def run(self) -> int:
        self.loop, self.stop = asyncio.get_running_loop(), asyncio.Event()
        listener = listen()
        threading.Thread(target=self.serve, args=(listener,), daemon=True, name="pipe").start()
        task = asyncio.create_task(self.engine.run(self.stop))
        while not self.stop.is_set() and not task.done():
            self.beat = time.time()                  # цикл живий: ядро відрізнить роботу від зависання
            if self.facade.busy:
                self.stop.set()
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass
        # Двигун помічає зупинку на наступній події; якщо їх немає — скасувати: finally однаково скидає буфер.
        await asyncio.wait({task}, timeout=STOP_WAIT)
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=STOP_WAIT)
        if task.done() and not task.cancelled() and task.exception():
            raise task.exception()
        return BUSY if self.facade.busy else 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    log = logging.getLogger("collector")
    from . import vault_file
    vault_file.install()                             # окремий процес: паролі бере зі сховища сам (AH-317)
    child = Child(log)
    C = child.engine.module()
    if C is None:
        return 2
    if not child.engine._acquire_mutex():
        log.warning("колектор: базу вже веде інший процес — виходжу")
        return BUSY
    child.engine._acquire_mutex = lambda: True       # м'ютекс уже наш, двигунові питати вдруге не треба
    try:
        repair(C.STORE_DIR, log)
    except OSError as e:
        log.warning("колектор: перевірка файлів не вдалась: %r", e)
    return asyncio.run(child.run())


if __name__ == "__main__":
    code = main()
    logging.shutdown()
    os._exit(code)                                   # потік каналу чекає з'єднання — не затримувати вихід
