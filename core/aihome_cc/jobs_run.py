"""Один запуск власного завдання: процес, його вивід, код і журнал (винесено з jobs.py, AH-270).

Вивід іде у файл, а не в канал ядра: коли ядро зупинилось посеред запуску, завдання спокійно працює далі. Нове ядро
впізнає цей процес (os_child.py), другого не запускає й дочекається справжнього коду виходу.
"""
from __future__ import annotations
import os
import pathlib
import subprocess
import sys
import threading
import time

from . import os_child
from .os_process import NO_WINDOW

LOG_KEEP = 256 * 1024           # байт журналу на завдання
MAX_OUT = 200 * 2 ** 20         # байт виводу за один запуск: більше — завдання зациклилось і заповнює диск
NOISY = "вивід понад 200 МБ: зупинено"
INTERRUPTED = "ядро перезапустилось під час запуску: підсумок невідомий"


class JobRun:
    def _run(self, jid: str, d: dict) -> None:
        t0 = time.time()
        exe = pathlib.Path(sys.executable)
        swap = {"python": exe.with_name("python.exe"), "pythonw": exe.with_name("pythonw.exe")}
        cmd = [str(swap[a] if a in swap and swap[a].exists() else sys.executable if a in swap else a) for a in d["command"]]
        limit = float(d.get("timeout_sec", 600))
        code, note, name, text = None, "", f"{jid}.{int(t0 * 1000)}.out", ""
        try:
            out = self._out(jid, name)
            try:
                p = subprocess.Popen(cmd, stdout=out or subprocess.DEVNULL, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                                     cwd=d.get("cwd") or None, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            finally:
                if out is not None:
                    out.close()
            self._child(jid, p.pid, name, limit)
            def over(sec: float) -> bool:
                try:
                    p.wait(sec)
                    return True
                except subprocess.TimeoutExpired:
                    return False
            note = self._watch(over, limit, name)
            if note:
                p.kill()
                p.wait(10)
            else:
                code = p.returncode
        except Exception as e:           # noqa: BLE001 — підсумок має дійти до людини
            note = note or f"не запустилось: {e!r}"[:200]
        text = self._said(name)
        self._finish(jid, t0, code, note, text, d)

    def _watch(self, over, limit: float, name: str) -> str:
        """Чекати кінця; over(с) — чи вже скінчилось. Повертає, чому час зупинити, або порожньо."""
        end = time.monotonic() + limit
        while True:
            left = end - time.monotonic()
            if over(max(0.0, min(left, 5.0))):
                return ""
            if left <= 0:
                return "таймаут"
            try:
                if name and (self._logs / name).stat().st_size > MAX_OUT:
                    return NOISY
            except OSError:
                pass

    def _sweep(self) -> None:
        """Вивід завдань, яких уже ніхто не чекає (завдання прибрали чи файл тримав його нащадок)."""
        busy = {(st.get("child") or {}).get("out") for st in self._st.values() if isinstance(st, dict) and isinstance(st.get("child"), dict)}
        for p in self._logs.glob("*.out"):
            try:
                if p.name not in busy and p.name[:-4].rpartition(".")[2].isdigit() and time.time() - p.stat().st_mtime > 86400:
                    p.unlink()
            except OSError:
                pass

    def retry(self) -> None:
        """Кінець завдання не ліг на диск: записати тепер, інакше наступне ядро назве відомий підсумок невідомим."""
        if self._unsaved:
            with self._lock:
                try:
                    self._save()
                    self._unsaved = False
                except OSError:
                    pass

    def _out(self, jid: str, name: str):
        """Файл для виводу. Не створився — завдання однаково запускається, лише без журналу."""
        try:
            self._logs.mkdir(parents=True, exist_ok=True)
            for old in self._logs.glob(f"{jid}.*.out"):       # лишився від запуску, якого вже ніхто не чекає
                if old.name[len(jid) + 1:-4].isdigit():
                    self._drop(old.name)
            return (self._logs / name).open("wb")
        except OSError as e:
            self.log.warning("завдання '%s': вивід не записуватиметься: %r", jid, e)
            return None

    def _drop(self, name: str) -> None:
        try:
            (self._logs / name).unlink(missing_ok=True)
        except OSError:                  # його ще тримає нащадок завдання: приберемо наступного разу
            pass

    def _said(self, name: str) -> str:
        try:
            with (self._logs / name).open("rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - LOG_KEEP))
                text = f.read().decode("utf-8", errors="replace")
        except OSError:
            return ""
        self._drop(name)
        return text

    def _child(self, jid: str, pid: int, name: str, limit: float) -> None:
        """Прикмети процесу — на диск: за ними його впізнає наступне ядро."""
        try:
            born = os_child.mark(pid)
            with self._lock:
                self._s(jid)["child"] = {**born, "out": name, "limit": limit}
                self._save()
        except Exception as e:           # noqa: BLE001 — без прикмет після збою буде «невідомо»; завдання через це не спиняємо
            self.log.warning("завдання '%s': прикмети процесу не записано: %r", jid, e)

    def _finish(self, jid: str, t0: float, code: int | None, note: str, text: str, d: dict, unknown: bool = False) -> None:
        dur = time.time() - t0
        self._append_log(jid, t0, code, note, dur, text)
        with self._lock:
            self._running.pop(jid, None)
            st = self._s(jid)
            for k in ("running_since", "child", "last_unknown"):
                st.pop(k, None)
            st.update(last_start=t0, last_end=time.time(), last_code=code, last_note=note, last_ms=int(dur * 1000))
            if unknown:
                st["last_unknown"] = True
            if st.pop("catching", None):
                self._catchup_after = max(self._catchup_after, self._now() + 60)   # перепочинок між надолуженнями
            if code == 0:
                st["last_ok"] = t0
            st["runs"] = st.get("runs", 0) + 1
            if code != 0 and not unknown:
                st["fails"] = st.get("fails", 0) + 1
                st["last_fail"] = t0
            if not d.get("every_sec"):
                self._copy.stale()                  # за старою копією добовий запуск «надолужили» б удруге
            try:
                self._save()
                self._unsaved = False
            except OSError as e:
                self._unsaved = True
                self.log.warning("завдання '%s': підсумок не записано, спробую ще: %r", jid, e)
        if code != 0:
            self.log.warning("завдання '%s': %s", jid, note or f"код {code}")

    # ---- після перезапуску ядра ----
    def _adopt(self, jid: str, since: float, child) -> bool:
        """Процес минулого ядра ще працює — чекаємо на нього далі."""
        try:
            proc = os_child.find(child)
        except Exception as e:           # noqa: BLE001
            self.log.warning("завдання '%s': чи живий його процес, не з'ясовано: %r", jid, e)
            return False
        if proc is None:
            return False
        self._running[jid] = since
        self.log.info("завдання '%s' пережило перезапуск ядра: чекаю, доки закінчить", jid)
        threading.Thread(target=self._await, args=(jid, since, child, proc), daemon=True, name=f"job-{jid}").start()
        return True

    def _await(self, jid: str, since: float, child: dict, proc) -> None:
        limit = child.get("limit")
        limit = float(limit) if isinstance(limit, (int, float)) and not isinstance(limit, bool) else 600.0
        note, unknown = "", False
        try:
            code = None

            def over(sec: float) -> bool:
                nonlocal code
                done, code = proc.wait(sec)
                return done
            note = self._watch(over, max(0.0, since + limit - time.time()), self._name(jid, child))
            if note:
                code = None
                proc.kill()
                proc.wait(10)
            elif code is None:
                note, unknown = INTERRUPTED, True
        finally:
            proc.close()
        self._finish(jid, since, code, note, self._said(self._name(jid, child)), self._defs.get(jid) or {}, unknown)

    def _leftover(self, jid: str, since: float, child) -> None:
        """Процесу вже немає, а коду ніхто не бачив: вивід, який він лишив, — у журнал завдання."""
        name = self._name(jid, child)
        text = self._said(name) if name else ""
        if text.strip():
            self._append_log(jid, since, None, INTERRUPTED, 0.0, text)

    @staticmethod
    def _name(jid: str, child) -> str:
        """Назва файла з диска: лише така, яку дали б ми самі."""
        name = child.get("out") if isinstance(child, dict) else None
        mine = isinstance(name, str) and name.startswith(jid + ".") and name.endswith(".out") and name[len(jid) + 1:-4].isdigit()
        return name if mine else ""

    # ---- журнал ----
    def _append_log(self, jid, t0, code, note, dur, text) -> None:
        try:
            self._logs.mkdir(parents=True, exist_ok=True)
            p = self._logs / f"{jid}.log"
            head = f"--- {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t0))} · {dur:.1f} с · " \
                   f"{note or ('ok' if code == 0 else f'код {code}')}\n"
            old = p.read_bytes()[-LOG_KEEP:] if p.exists() else b""
            p.write_bytes(old + (head + (text.rstrip() + "\n" if text.strip() else "")).encode("utf-8"))
        except Exception as e:           # noqa: BLE001
            self.log.warning("завдання '%s': журнал не записано: %r", jid, e)

    def log_tail(self, jid: str, lines: int = 200) -> str:
        if jid not in self._defs:
            raise KeyError(jid)
        p = self._logs / f"{jid}.log"
        if not p.exists():
            return ""
        return "\n".join(p.read_bytes()[-LOG_KEEP:].decode("utf-8", errors="replace").splitlines()[-lines:])
