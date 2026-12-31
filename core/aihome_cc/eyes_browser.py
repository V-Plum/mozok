"""Невидимий браузер для знімка дашборда (AH-230): пошук, запуск і керування трубою — Windows і Linux.

Труба, а не порт: інші програми комп'ютера до цього браузера не дістануться. У Windows її кінці називають прапорцем,
у Linux Chromium завжди читає дескриптор 3 і пише у 4.
"""
from __future__ import annotations
import json
import os
import pathlib
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

FOLDER = "mozok-eyes-"
# Кінці труби стають дескрипторами 3 і 4 вже в новому процесі, перед самим браузером: у ядрі багато потоків, тож
# виконувати код між fork і exec (preexec_fn) не можна. Номери тут завжди більші за 9 — затерти один одного не можуть.
_AS_3_4 = "import os,sys; a,b=int(sys.argv[1]),int(sys.argv[2]); os.dup2(a,3); os.dup2(b,4); os.close(a); os.close(b); os.execv(sys.argv[3],sys.argv[3:])"


def find_browser() -> str | None:
    if sys.platform != "win32":
        # Спершу ті, що ставляться пакетом зі своїм профілем AppArmor: без нього Ubuntu не дає браузерові пісочниці, і він не стартує.
        names = ("google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable", "chromium", "chromium-browser")
        return next((p for p in map(shutil.which, names) if p), None)
    import winreg
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            p = winreg.QueryValue(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")
            if p and pathlib.Path(p).is_file():
                return p
        except OSError:
            pass
    return None


def _start_windows(exe: str, args: list[str], in_r: int, out_w: int) -> subprocess.Popen:
    import msvcrt
    handles = [msvcrt.get_osfhandle(in_r), msvcrt.get_osfhandle(out_w)]
    for h in handles:
        os.set_handle_inheritable(h, True)
    si = subprocess.STARTUPINFO()
    si.lpAttributeList = {"handle_list": handles}
    return subprocess.Popen([exe, f"--remote-debugging-io-pipes={handles[0]},{handles[1]}", *args], startupinfo=si, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _start_posix(exe: str, args: list[str], in_r: int, out_w: int) -> subprocess.Popen:
    import fcntl
    ends: list[int] = []
    try:
        for fd in (in_r, out_w):
            ends.append(fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10))
        # Окремий сеанс: Chromium — дерево процесів, і зупиняємо його цілим (kill).
        return subprocess.Popen([sys.executable, "-I", "-S", "-c", _AS_3_4, *map(str, ends), exe, *args], pass_fds=ends, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        for fd in ends:
            os.close(fd)


class Browser:
    """Невидимий браузер, яким керує лише цей процес: команди йдуть успадкованою трубою, порту немає."""

    def __init__(self, exe: str, width: int):
        _sweep_dirs()
        self.dir = tempfile.mkdtemp(prefix=FOLDER)
        self.proc, self._n, self._q, self._ends = None, 0, queue.Queue(), []
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        try:
            args = ["--headless=new", "--remote-debugging-pipe", f"--user-data-dir={self.dir}", f"--window-size={width},900", "--no-first-run",
                    "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking", "--mute-audio",
                    "--hide-scrollbars", "about:blank"]
            self.proc = (_start_windows if sys.platform == "win32" else _start_posix)(exe, args, in_r, out_w)
        except BaseException:
            os.close(in_w), os.close(out_r)
            shutil.rmtree(self.dir, ignore_errors=True)
            raise
        finally:
            os.close(in_r), os.close(out_w)
        self._in, self._out = in_w, out_r
        threading.Thread(target=self._read, name="eyes-pipe", daemon=True).start()

    def _read(self) -> None:
        buf = b""
        try:
            while chunk := os.read(self._out, 1 << 16):
                buf += chunk
                *done, buf = buf.split(b"\0") if b"\0" in chunk else (buf,)
                for d in done:
                    self._q.put(json.loads(d))
        except (OSError, ValueError):
            pass
        finally:
            os.close(self._out)
            self._q.put(None)

    def cmd(self, method: str, session: str | None = None, timeout: float = 20, **params) -> dict:
        self._n += 1
        n, end = self._n, time.monotonic() + timeout
        raw = json.dumps({"id": n, "method": method, "params": params, **({"sessionId": session} if session else {})}).encode() + b"\0"
        try:
            while raw:
                raw = raw[os.write(self._in, raw):]
            while True:
                if time.monotonic() > end:              # сторінка сипле віконцями без кінця — черга порожньою не буде
                    raise queue.Empty
                m = self._q.get(timeout=max(0.05, end - time.monotonic()))
                if m is None:
                    raise OSError("browser closed")
                if m.get("method") == "Page.javascriptDialogOpening":      # віконце alert() зупиняє сторінку, доки його не закриють
                    self._n += 1
                    os.write(self._in, json.dumps({"id": self._n, "method": "Page.handleJavaScriptDialog", "params": {"accept": False},
                                                   "sessionId": m.get("sessionId")}).encode() + b"\0")
                if m.get("id") == n:
                    if "error" in m:
                        raise OSError(method)      # без тексту: у ньому може бути адреса чи наш сценарій із токеном
                    return m.get("result") or {}
        except queue.Empty:
            raise TimeoutError(method) from None

    def kill(self) -> None:
        if sys.platform == "win32":
            self.proc.kill()
            return
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass

    def close(self) -> None:
        try:
            self.cmd("Browser.close", timeout=3)
            self.proc.wait(3)
        except Exception:                   # noqa: BLE001
            self.kill()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
        try:
            os.close(self._in)
        except OSError:
            pass
        threading.Thread(target=_remove, args=(self.dir,), name="eyes-tidy", daemon=True).start()


def _remove(folder: str, tries: int = 60) -> None:
    """Дочірні процеси браузера відпускають файли не одразу, тож прибираємо без поспіху й не затримуючи відповідь."""
    for _ in range(tries):
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.exists(folder):
            return
        time.sleep(1)


def _sweep_dirs(age: float = 600) -> None:
    """Теки, що лишились після збою чи вимкнення ядра посеред знімка."""
    for d in pathlib.Path(tempfile.gettempdir()).glob(FOLDER + "*"):
        try:
            if d.is_dir() and time.time() - d.stat().st_mtime > age:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
