"""Постійні служби під наглядом ядра (AH-177).

Служба — довгий процес без вікна (монітор навантаження фаз, ONVIF-прокладка). Опис — у jobs.yaml
(блок `native:` із `service: true`); перелік потрібних дає реєстр завдань (`JobRegistry.service_defs`).
Наглядач тримає їх запущеними: стартує дочірнім процесом БЕЗ відчеплення (щоб лишались у зв'язці
оболонки Mozok і закривались разом із нею), піднімає після падіння з наростаючою затримкою, пише
вивід у logs/jobs/<id>.log, а стан і останній код виходу віддає в API.

Двох копій не буває: перед стартом наглядач дивиться командні рядки процесів. Копія, яку раніше
запустило саме ядро (pid записано в state/services.json — ядро впало, а служба лишилась), — своя:
її зупиняємо й стартуємо заново. Чужа копія (задача Планувальника) — не чіпаємо й не стартуємо поруч.
"""
from __future__ import annotations
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time

from . import paths
from .os_process import NO_WINDOW, list_processes

_STATE = paths.STATE / "services.json"
_LOGS = paths.LOGS / "jobs"
_LOG_KEEP = 256 * 1024
BACKOFF = (5, 10, 20, 40, 80, 160, 300)      # с між спробами після падіння
STABLE_SEC = 60                               # стільки пропрацювала — лічильник падінь скидається
EXTERNAL_RECHECK = 60                         # с між перевірками, чи чужа копія ще працює

def _kill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)          # на Windows — TerminateProcess
    except OSError:
        pass


def _runs(cmd: str, match: str, command: list) -> bool:
    """Чи це справді служба, а не редактор чи агент, у чиєму рядку команди згадано її файл."""
    words = [w.strip('"') for w in re.findall(r'(?:[^\s"]|"[^"]*")+', cmd.lower())]
    if not words:
        return False
    exe = _program(words[0])
    if match in re.split(r"[/\\]", words[0])[-1]:                          # служба — сама програма
        return True
    args = words[1:]
    if re.fullmatch(r"node|bun|deno|perl|ruby|cmd|sh|bash|dash", exe):      # у цих файл служби — перше слово, решта — його аргументи
        args = [w for w in args if not re.match(r"-|/\w$", w)][:1]
    elif exe != _program(str(command[0]).lower()) and not re.fullmatch(r"python[\d.]*w?|pyw?", exe):
        return False
    own = {str(a).lower() for a in command[1:]}
    # Файл служби — окреме слово («тека з пробілом\\x.py» теж), а не згадка всередині тексту чи команди.
    return any(match in w and (" " not in w or w in own or match in _program(w) and " " not in _program(w)) for w in args) or " " in match and match in cmd.lower()


def _program(path: str) -> str:
    return re.split(r"[/\\]", path)[-1].removesuffix(".exe")


class ServiceSupervisor:
    def __init__(self, log, state: pathlib.Path = _STATE, logs: pathlib.Path = _LOGS,
                 lister=list_processes, killer=_kill, now=time.time):
        self.log, self._state_path, self._logs = log, state, logs
        self._list, self._kill, self._now = lister, killer, now
        self._lock = threading.RLock()
        self._procs: dict[str, subprocess.Popen] = {}
        self._info: dict[str, dict] = {}          # id → started, last_exit, crashes, starts, note, retry_at
        self._stopping = False
        try:
            self._pids = {k: int(v) for k, v in json.loads(state.read_text(encoding="utf-8")).items()}
        except Exception:      # noqa: BLE001 — файла немає або він зіпсований: чужих копій просто не впізнаємо
            self._pids = {}

    # ---- стан ----
    def _i(self, sid: str) -> dict:
        return self._info.setdefault(sid, {"started": None, "last_exit": None, "crashes": 0, "starts": 0,
                                           "note": "", "retry_at": 0.0, "fails": 0})

    def _save(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(json.dumps(self._pids), encoding="utf-8")
        except OSError as e:
            self.log.warning("служби: стан не записано: %r", e)

    def status(self, sid: str) -> dict | None:
        with self._lock:
            i = self._info.get(sid)
            p = self._procs.get(sid)
            if i is None and p is None:
                return None
            i = self._i(sid)
            alive = p is not None and p.poll() is None
            return {"running": alive, "pid": p.pid if alive else None, "started": i["started"] if alive else None,
                    "last_exit": i["last_exit"], "crashes": i["crashes"], "starts": i["starts"], "note": i["note"],
                    "retry_at": None if alive else i["retry_at"] or None}

    # ---- запуск і зупинка ----
    @staticmethod
    def _argv(d: dict) -> list[str]:
        exe = pathlib.Path(sys.executable)
        swap = {"python": exe.with_name("python.exe"), "pythonw": exe.with_name("pythonw.exe")}
        return [str(swap[a] if a in swap and swap[a].exists() else sys.executable if a in swap else a)
                for a in d["command"]]

    def _spawn(self, sid: str, d: dict) -> None:
        i = self._i(sid)
        match = str(d.get("match") or "").lower()
        if match:
            try:
                procs = self._list()
            except Exception as e:      # noqa: BLE001 — не знаємо, чи є копія: краще не плодити
                i.update(note="не вдалося перевірити, чи служба вже працює", retry_at=self._now() + EXTERNAL_RECHECK)
                self.log.warning("служба '%s': перелік процесів недоступний: %r", sid, e)
                return
            mine = self._pids.get(sid)        # свою впізнаємо за номером і згадкою файла, чужу — лише за справжнім запуском
            same = [pid for pid, cmd in procs if pid != os.getpid() and (pid == mine and match in cmd.lower() or _runs(cmd, match, d["command"]))]
            if mine in same:             # лишилась від попереднього запуску ядра — це наша, перезапускаємо під наглядом
                self.log.info("служба '%s': знайдено копію від попереднього запуску ядра (pid %s) — зупиняю", sid, mine)
                self._kill(mine)
                same.remove(mine)
            if same:
                i.update(note="уже працює поза Mozok (задача Планувальника Windows)",
                         retry_at=self._now() + EXTERNAL_RECHECK)
                return
        try:
            self._logs.mkdir(parents=True, exist_ok=True)
            path = self._logs / f"{sid}.log"
            if path.exists() and path.stat().st_size > 2 * _LOG_KEEP:
                path.write_bytes(path.read_bytes()[-_LOG_KEEP:])
            out = open(path, "ab")
            out.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} · старт служби\n".encode("utf-8"))
            out.flush()
            # Без DETACHED і без BREAKAWAY: служба лишається у зв'язці оболонки й закривається разом із Mozok.
            p = subprocess.Popen(self._argv(d), cwd=d.get("cwd") or None, creationflags=NO_WINDOW,
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                 env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            out.close()
        except Exception as e:      # noqa: BLE001
            i["fails"] += 1
            i.update(note=f"не запустилась: {e!r}"[:160], last_exit=None,
                     retry_at=self._now() + BACKOFF[min(i["fails"], len(BACKOFF)) - 1])
            self.log.warning("служба '%s' не запустилась: %r", sid, e)
            return
        self._procs[sid] = p
        self._pids[sid] = p.pid
        self._save()
        i.update(started=self._now(), note="", retry_at=0.0)
        i["starts"] += 1
        self.log.info("служба '%s' запущена (pid %s)", sid, p.pid)

    def _stop(self, sid: str, why: str = "") -> None:
        p = self._procs.pop(sid, None)
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
            self.log.info("служба '%s' зупинена%s", sid, f" ({why})" if why else "")
        if self._pids.pop(sid, None) is not None:
            self._save()

    def sync(self, wanted: dict[str, dict]) -> None:
        """Привести дійсність до переліку потрібних служб. Викликає двигун завдань раз на кілька секунд."""
        with self._lock:
            if self._stopping:
                return
            for sid in [s for s in self._procs if s not in wanted]:
                self._stop(sid, "вимкнено")
                self._i(sid).update(note="", retry_at=0.0, fails=0)
            now = self._now()
            for sid, d in wanted.items():
                i = self._i(sid)
                p = self._procs.get(sid)
                if p is not None:
                    code = p.poll()
                    if code is None:
                        if i["fails"] and i["started"] and now - i["started"] >= STABLE_SEC:
                            i["fails"] = 0
                        continue
                    self._procs.pop(sid, None)
                    i["crashes"] += 1
                    i["fails"] += 1
                    delay = BACKOFF[min(i["fails"], len(BACKOFF)) - 1]
                    i.update(last_exit=code, note=f"завершилась із кодом {code}; наступна спроба за {delay} с",
                             retry_at=now + delay)
                    self.log.warning("служба '%s' завершилась (код %s) — підніму за %s с", sid, code, delay)
                    continue
                if now >= i["retry_at"]:
                    self._spawn(sid, d)

    def restart(self, sid: str) -> None:
        with self._lock:
            self._stop(sid, "перезапуск")
            self._i(sid).update(retry_at=0.0, fails=0, note="")

    def stop_all(self) -> None:
        """Ядро завершується: служби зупинити, щоб наступний запуск не знайшов сиріт."""
        with self._lock:
            self._stopping = True
            for sid in list(self._procs):
                self._stop(sid, "ядро завершується")
