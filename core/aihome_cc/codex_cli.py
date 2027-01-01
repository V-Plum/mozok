"""Codex на цьому комп'ютері (AH-237): де він, чи виконано вхід, які моделі дає підписка і скільки її використано.

Усе — від самого офіційного CLI: `codex app-server` відповідає на запити JSON по stdio. Mozok не читає файла входу
Codex, не має ключів API і приймає лише вхід через ChatGPT (підписку). З відповіді про вхід береться сам факт —
ні пошти, ні назви робочого простору ядро не зберігає.
"""
from __future__ import annotations
import json
import os
import queue
import re
import subprocess
import threading
import time

from . import __version__, safe_json
from .agents import codex_exe
from .os_process import NO_WINDOW

CLIENT = {"clientInfo": {"name": "mozok", "title": "Mozok", "version": __version__}}
FRESH, RETRY = 30 * 60, 5 * 60        # вдалі відомості живуть пів години; після невдачі наступна спроба — за п'ять хвилин
NAMES = {300: "five_hour", 10080: "seven_day"}
_NAME = re.compile(r"^[\w.:/-]{1,80}$")
NO_LOGIN = "Codex не увійшов у ChatGPT. Відкрийте вкладку Codex на сторінці «Агенти» й увійдіть під своєю підпискою."
LOGIN_KEY = "Codex увійшов не через ChatGPT. Mozok працює з Codex лише під підпискою, без ключів API."


def clean_env() -> dict:
    """Оточення для Codex без ключів API: він працює лише під підпискою."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for k in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        env.pop(k, None)
    return env


def login_problem(answer) -> str:
    """Порожньо — вхід через ChatGPT є; інакше — що сказати людині."""
    acc = answer.get("account") if isinstance(answer, dict) else None
    if not isinstance(acc, dict):
        return NO_LOGIN
    return "" if acc.get("type") == "chatgpt" else LOGIN_KEY


def limits_of(raw) -> list[dict]:
    """Вікна ліміту підписки у вигляді, який уже знає інтерфейс: [{id, used, resets_at}]."""
    snap = raw.get("rateLimits") if isinstance(raw, dict) else None
    out = []
    for key in ("primary", "secondary"):
        w = snap.get(key) if isinstance(snap, dict) else None
        used = w.get("usedPercent") if isinstance(w, dict) else None
        if isinstance(used, bool) or not isinstance(used, (int, float)):
            continue
        mins, at = w.get("windowDurationMins"), w.get("resetsAt")
        out.append({"id": NAMES.get(mins, f"{mins} min" if isinstance(mins, int) and not isinstance(mins, bool) else key), "used": used,
                    "resets_at": at if isinstance(at, (int, float)) and not isinstance(at, bool) else None})
    return out


def models_of(raw) -> list[dict]:
    out = []
    for m in raw.get("data") or [] if isinstance(raw, dict) else []:
        if not isinstance(m, dict) or m.get("hidden") or not isinstance(m.get("id"), str) or not _NAME.match(m["id"]):
            continue
        efforts = [e.get("reasoningEffort") for e in m.get("supportedReasoningEfforts") or [] if isinstance(e, dict)]
        out.append({"id": m["id"], "title": str(m.get("displayName") or m["id"])[:60],
                    "efforts": [e for e in efforts if isinstance(e, str) and _NAME.match(e)], "default": m.get("isDefault") is True})
    return out[:40]


class CodexCli:
    def __init__(self, log, exe=codex_exe, spawn=None, now=time.time, background: bool = True):
        self.log, self._find, self.now, self.background = log, exe, now, background
        self._spawn = spawn or self._popen
        self._lock, self._work = threading.Lock(), threading.Lock()
        self._exe: tuple[float, str | None] = (-1e9, None)
        self._state: dict = {"models": [], "limits": [], "limits_at": None, "problem": "", "ready": False}
        self._at = -1e9                  # коли пробували востаннє
        self._busy = False
        self._asked = False              # чи вже є хоч якась відповідь: до неї «не ввійшли» казати не можна

    @staticmethod
    def _popen(argv):
        return subprocess.Popen(argv, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                encoding="utf-8", errors="replace", bufsize=1, creationflags=NO_WINDOW)

    def forget(self) -> None:
        """Де Codex, спитати знову: щось могло змінитись."""
        self._exe = (-1e9, None)

    def exe(self) -> str | None:
        at, found = self._exe
        if time.monotonic() - at > 15:
            found = self._find()
            self._exe = (time.monotonic(), found)
        return found

    # ---- відомості від CLI ----
    def _due(self, retry: float = RETRY) -> bool:
        return self.now() - self._at > (FRESH if self._state["ready"] else retry) or self.now() < self._at

    def refresh(self, wait: float = 25.0) -> None:
        """Спитати CLI зараз. Одночасних запитів не буває: другий чекає на перший і бере його відповідь."""
        begun = self._at
        with self._work:
            if self._at != begun and self._state["ready"]:
                return
            self._at = self.now()
            exe = self.exe()
            if not exe:
                return
            try:
                got = self._ask(exe, wait)
            except (OSError, ValueError, RuntimeError) as e:
                self.log.info("Codex: відомостей не отримано: %s", e)
                with self._lock:
                    self._state["ready"] = False
                    self._state["problem"] = "Codex не відповів на запит про вхід і моделі."
                    self._asked = True
                return
            with self._lock:
                self._state.update(got)
                self._asked = True

    def _ask(self, exe: str, wait: float) -> dict:
        p = self._spawn([exe, "app-server"])
        lines: queue.Queue = queue.Queue()

        def read():
            for ln in p.stdout:
                lines.put(ln)
            lines.put(None)
        threading.Thread(target=read, daemon=True, name="codex-info").start()
        end = time.monotonic() + wait
        try:
            def call(n: int, method: str, params: dict, optional: bool = False):
                p.stdin.write(json.dumps({"method": method, "id": n, "params": params}) + "\n")
                p.stdin.flush()
                while True:
                    try:
                        ln = lines.get(timeout=max(0.05, end - time.monotonic()))
                    except queue.Empty:
                        raise RuntimeError(f"немає відповіді на {method}") from None
                    if ln is None:
                        raise RuntimeError(f"процес завершився на {method}")
                    try:
                        o = safe_json.loads(ln)
                    except ValueError:
                        continue
                    if isinstance(o, dict) and o.get("id") == n and "method" not in o:
                        if "result" in o:
                            return o["result"]
                        if optional:
                            return {}
                        raise RuntimeError(f"відмова на {method}")
            call(1, "initialize", CLIENT)
            p.stdin.write('{"method": "initialized"}\n')
            p.stdin.flush()
            problem = login_problem(call(2, "account/read", {"refreshToken": False}))
            if problem:
                return {"problem": problem, "ready": False, "models": [], "limits": []}
            models = models_of(call(3, "model/list", {}))
            limits = limits_of(call(4, "account/rateLimits/read", {}, optional=True))
            return {"problem": "", "ready": True, "models": models, "limits": limits, "limits_at": self.now() if limits else None}
        finally:
            try:
                p.kill()
            except OSError:
                pass

    def _known(self, retry: float = RETRY) -> dict:
        """Те, що є; застаріле оновлюється у фоні, щоб вікно не чекало на запуск CLI."""
        if self.background and self._due(retry) and self.exe():
            with self._lock:
                go, self._busy = not self._busy, True
            if go:
                def run():
                    try:
                        self.refresh()
                    finally:
                        self._busy = False
                threading.Thread(target=run, daemon=True, name="codex-refresh").start()
        with self._lock:
            return dict(self._state)

    def _sure(self) -> dict:
        """Для рішення (створити розмову, змінити модель) потрібен сам перелік: ще не питали — спитати й дочекатись."""
        if not self._state["ready"] and (self._due() or self._busy):
            self.refresh()
        with self._lock:
            return dict(self._state)

    def signed_in(self) -> bool:
        """Чи виконано вхід; ще не питали — спитати й дочекатись."""
        return bool(self.exe()) and bool(self._sure()["ready"])

    def models(self) -> tuple:
        return tuple(m["id"] for m in self._sure()["models"])

    def efforts(self, model: str = "") -> tuple:
        """Зусилля названої моделі; без назви — усіх."""
        return tuple(dict.fromkeys(e for m in self._sure()["models"] if model in ("", m["id"]) for e in m["efforts"]))

    def problem(self) -> str:
        """Чому переліку моделей немає; порожньо — він є."""
        s = self._sure()
        return "" if s["models"] else s["problem"] or "Codex не відповів. Спробуйте ще раз за хвилину."

    def saw_limits(self, raw) -> None:
        """Ліміти, про які повідомила сама розмова, — свіжіші за опитані. Неповне повідомлення не стирає решти."""
        rows = limits_of(raw)
        if rows:
            with self._lock:
                have = {i["id"]: i for i in self._state["limits"]}
                have.update({i["id"]: i for i in rows})
                self._state.update(limits=list(have.values()), limits_at=self.now())

    def limits(self) -> dict | None:
        with self._lock:
            rows, at = list(self._state["limits"]), self._state["limits_at"]
        now, order = self.now(), {"five_hour": 0, "seven_day": 1}
        items = [{**i, "expired": bool(i.get("resets_at") and i["resets_at"] < now)} for i in rows]
        return {"items": sorted(items, key=lambda i: order.get(i["id"], 9)), "updated": at} if items else None

    def describe(self, retry: float = RETRY) -> dict:
        """retry — як скоро питати знову, коли CLI ще не готовий: майстер чекає, поки людина саме входить."""
        s = self._known(retry)
        return {"available": bool(self.exe()), "asked": self._asked, "ready": s["ready"], "problem": s["problem"], "models": s["models"],
                "efforts": list(dict.fromkeys(e for m in s["models"] for e in m["efforts"])), "limits": self.limits()}
