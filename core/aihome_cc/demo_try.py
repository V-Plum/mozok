"""«Спробувати без Home Assistant» (AH-299): демо кнопкою з майстра першого запуску.

Поруч зі справжнім ядром запускається окремий процес (core/tools/demo_button.py) зі своїм ядром, портами й одноразовою
текою; сторінку він віддає у браузер. Тут лише нагляд за ним: запустити, відкрити, закінчити. Процес тримається нашого
stdin, тож разом із цим ядром зникає і демо. Адреса сторінки містить токен демо-ядра: назовні вона не виходить, відкриває
її саме ядро.
"""
from __future__ import annotations
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import paths, safe_json
from .os_process import NO_WINDOW, kill_tree

SCRIPT = paths.CODE / "tools" / "demo_button.py"
PREFIX, MARK = "mozok-demo-try-", "demo.marker"      # тека демо у %TEMP% і позначка в ній (та сама, що в demo.py)
WHY = {
    "ports": "Демо не запустилось: потрібні йому порти зайняті іншими програмами.",
    "page": "Демо не запустилось: у цій установці немає сторінок інтерфейсу.",
    "start": "Демо не запустилось. Спробуйте ще раз; якщо не допоможе, перезапустіть Mozok.",
}
NO_BROWSER = "Демо працює, але браузер не відкрився. Натисніть «Відкрити»."


def sweep(root: pathlib.Path | None = None, now: float | None = None, age: float = 86400) -> None:
    """Прибрати теки демо, які закрили разом із комп'ютером чи вбили: лише з позначкою, якої ніхто не поновлював добу."""
    for p in (root or pathlib.Path(tempfile.gettempdir())).glob(PREFIX + "*"):
        try:
            if (now or time.time()) - (p / MARK).stat().st_mtime > age:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


class DemoTry:
    def __init__(self, log, opener, script=SCRIPT, popen=subprocess.Popen):
        self.log, self._opener, self._script, self._popen = log, opener, script, popen      # opener() — чим відкрити адресу, або None
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._url = self._error = ""

    def available(self) -> bool:
        """Лише там, де ядро працює у сеансі людини й може відкрити їй браузер (не служба Linux і не саме демо)."""
        return bool(self._opener()) and self._script.is_file()

    def public(self) -> dict | None:
        if not self.available():
            return None
        with self._lock:
            state = "off" if self._proc is None else "on" if self._url else "starting"
            return {"state": state, "error": self._error}

    def start(self, lang: str) -> None:
        with self._lock:
            if self._proc is not None:
                return
            env = {k: v for k, v in os.environ.items() if not k.startswith(("MOZOK_", "CC_", "HA_", "CLAUDE"))}
            self._error = self._url = ""
            try:
                p = self._popen([sys.executable, "-X", "utf8", str(self._script), "en" if lang == "en" else "uk"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace", env=env, cwd=str(self._script.parent), creationflags=NO_WINDOW, start_new_session=os.name != "nt")
            except OSError as e:
                self.log.warning("демо: процес не запустився: %r", e)
                self._error = WHY["start"]
                return
            self._proc = p
        threading.Thread(target=self._watch, args=(p,), daemon=True, name="demo-try").start()

    def _watch(self, p) -> None:
        """Перший рядок — адреса або причина відмови; кінець виводу — демо завершилось (зокрема кнопкою в самому демо)."""
        try:
            said = safe_json.loads(p.stdout.readline() or "{}")
        except (OSError, ValueError):
            said = {}
        said = said if isinstance(said, dict) else {}
        url = str(said.get("url") or "")
        if url.startswith("http://127.0.0.1:"):
            with self._lock:
                mine = self._proc is p
                if mine:
                    self._url = url
            if mine:
                self.show()
        try:
            while p.stdout.read(4096):
                pass
        except (OSError, ValueError):
            pass
        p.wait()
        if said.get("why"):
            self.log.warning("демо не запустилось: %s", said["why"])
        with self._lock:
            if self._proc is p:
                if not self._url:
                    self._error = WHY.get(str(said.get("error")), WHY["start"])
                self._proc, self._url = None, ""

    def show(self) -> bool:
        with self._lock:
            url, opener = self._url, self._opener()
        try:
            if not url or not opener:
                return False
            opener(url)
            note = ""
        except OSError:
            note = NO_BROWSER
        with self._lock:
            self._error = note
        return not note

    def stop(self, wait: float = 45) -> None:
        """Закрити stdin — і процес сам зупинить своє ядро й прибере теку. Не встиг — вбиваємо разом із нащадками."""
        with self._lock:
            p, self._proc, self._url, self._error = self._proc, None, "", ""
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass

        def end():
            try:
                p.wait(wait)
            except subprocess.TimeoutExpired:
                self.log.warning("демо не завершилось саме, зупиняю")
                kill_tree(p)
        threading.Thread(target=end, daemon=True, name="demo-end").start()
