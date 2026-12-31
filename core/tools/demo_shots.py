"""Знімки екрана з демо-режиму (AH-271): сторінки Mozok на вигаданому домі.

    python core/tools/demo_shots.py [--out docs/screens] [--lang uk en] [--theme light dark] [--pages overview updates …]

Що робить: запускає демо-ядро (demo.py) у теці з нейтральною назвою, піднімає інтерфейс із поточного коду
(`bun run dev`, порт 1420 — готову збірку app/build не чіпає), відкриває його в Edge без вікна й знімає сторінки.
Тека даних — C:\\MozokDemo (створюється й прибирається): шлях потрапляє на знімки, тож у ньому немає імені користувача.

Кожен знімок перед публікацією слід переглянути оком.
"""
from __future__ import annotations
import argparse
import base64
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import demo  # noqa: E402
import demo_seed  # noqa: E402

DATA = pathlib.Path(r"C:\MozokDemo")
UI_PORT, CORE_PORT = 1420, 8797
CDP_PORT = 0                    # 0 — браузер сам бере вільний порт
# Лише сторінки без назви комп'ютера й адрес мережі: «Налаштування» показують їх навіть у демо.
PAGES = ["overview", "updates", "backups", "setup", "agents"]
EDGE = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe"]


def listening(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def wait_port(port: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if listening(port):
            return True
        time.sleep(0.5)
    return False


def ours() -> bool:
    """Чи на порту інтерфейсу справді сторінка з ЦІЄЇ теки: в адресу піде токен демо-ядра, а знімати треба поточний код."""
    base = f"http://localhost:{UI_PORT}"
    try:
        with urllib.request.urlopen(base + "/", timeout=30) as f:
            if b"<title>Mozok</title>" not in f.read():
                return False
        with urllib.request.urlopen(f"{base}/@fs/{(REPO / 'app/src/lib/core.svelte.ts').as_posix()}", timeout=30) as f:
            return f.status == 200
    except OSError:
        return False


class Browser:
    """Edge без вікна, керований через DevTools: стільки, скільки треба для знімка."""

    def __init__(self, width: int, height: int):
        from websockets.sync.client import connect
        exe = next((p for p in EDGE if os.path.exists(p)), None)
        if exe is None:
            raise SystemExit("Не знайдено Edge чи Chrome для знімків.")
        self.profile = tempfile.mkdtemp(prefix="mozok-shots-")
        self.proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={self.profile}", f"--window-size={width},{height}",
                                      "--hide-scrollbars", "--no-first-run", "--disable-extensions", "--force-device-scale-factor=1", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port = self._port()
        if not port or not wait_port(port, 20):
            self.proc.kill()
            raise SystemExit("Браузер для знімків не запустився.")
        tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5).read())
        page = next(t for t in tabs if t.get("type") == "page")
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=64 * 2**20)
        self.n = 0
        self.cmd("Page.enable")
        self.cmd("Runtime.enable")

    def _port(self) -> int:
        """Порт DevTools: заданий або той, що його браузер записав у свій профіль."""
        note, end = pathlib.Path(self.profile) / "DevToolsActivePort", time.time() + 20
        while not CDP_PORT and time.time() < end:
            try:
                return int(note.read_text(encoding="ascii").split()[0])
            except (OSError, ValueError, IndexError):
                time.sleep(0.2)
        return CDP_PORT

    def cmd(self, method: str, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv(timeout=60))
            if m.get("id") == self.n:
                return m.get("result") or {}

    def js(self, expr: str):
        return (self.cmd("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True).get("result") or {}).get("value")

    def shot(self, path: pathlib.Path) -> None:
        data = self.cmd("Page.captureScreenshot", format="png")["data"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))

    def close(self) -> None:
        try:
            self.cmd("Browser.close")
        except Exception:                 # noqa: BLE001
            pass
        try:
            self.proc.wait(10)
        except Exception:                 # noqa: BLE001
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Screenshots of Mozok on the made-up home.")
    ap.add_argument("--out", default=str(REPO / "docs" / "screens"))
    ap.add_argument("--lang", nargs="+", default=["en", "uk"], choices=("uk", "en"))
    ap.add_argument("--theme", nargs="+", default=["dark", "light"], choices=("light", "dark"))
    ap.add_argument("--pages", nargs="+", default=PAGES)
    ap.add_argument("--size", default="1360x860")
    args = ap.parse_args()
    width, height = (int(x) for x in args.size.split("x"))
    out = pathlib.Path(args.out)
    if DATA.exists():
        raise SystemExit(f"Тека {DATA} уже є: приберіть її (це одноразова тека демо).")

    ui = None
    if not listening(UI_PORT):
        ui = subprocess.Popen("bun run dev", cwd=str(REPO / "app"), shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not wait_port(UI_PORT, 90):
            ui.kill()
            raise SystemExit("Інтерфейс (bun run dev) не піднявся на порту 1420.")
    browser = None
    try:
        if not ours():
            raise SystemExit(f"На порту {UI_PORT} відповідає не інтерфейс Mozok із цієї теки: закрийте ту програму й повторіть.")
        for lang in args.lang:
            DATA.mkdir()
            try:
                proc, stop, data, token = demo.start(CORE_PORT, lang, DATA, demo_seed.seed, agent=True)
            except BaseException:
                shutil.rmtree(DATA, ignore_errors=True)
                raise
            try:
                bad = demo_seed.warm(CORE_PORT, token, data, lang)
                if bad:
                    print("seed problems:", bad)
                time.sleep(75 if {"overview", "updates", "backups"} & set(args.pages) else 5)            # сторінка копій тримає стан пів хвилини; вартовий і другий замір процесора встигають
                browser = Browser(width, height)
                # Розмови — останніми: запит дозволу від вигаданого агента інакше закривав би решту сторінок.
                # Майстер — перед ними: відкритий, він додає пункт у меню кожної сторінки.
                order = sorted(args.pages, key=lambda p: (p == "agents", p == "setup"))
                for page, theme in [(p, th) for p in order for th in args.theme]:
                    if page == "setup" and theme == args.theme[0]:
                        demo_seed._call(CORE_PORT, token, "POST", "/api/v1/setup", {"action": "start"})
                    if page == "agents" and theme == args.theme[0]:
                        demo_seed._call(CORE_PORT, token, "POST", "/api/v1/setup", {"action": "hide"})
                        bad = demo_seed.chats(CORE_PORT, token, data, lang)
                        if bad:
                            print("seed problems:", bad)
                        time.sleep(8)
                    prefs = json.dumps({"theme": theme, "lang": lang, "anim": "off"})
                    browser.cmd("Page.addScriptToEvaluateOnNewDocument",
                                source=f"try{{localStorage.setItem('cc.prefs',{json.dumps(prefs)});localStorage.setItem('cc.theme',{json.dumps(theme)});}}catch(e){{}}")
                    browser.cmd("Page.navigate", url=f"http://localhost:{UI_PORT}/?core=http://127.0.0.1:{CORE_PORT}&token={token}&page={page}")
                    time.sleep(7)
                    browser.shot(out / f"{page}-{theme}-{lang}.png")
                    print("shot", f"{page}-{theme}-{lang}.png")
                browser.close()
                browser = None
            finally:
                stop()
                time.sleep(1)
                shutil.rmtree(DATA, ignore_errors=True)
    finally:
        if browser is not None:
            browser.close()
        if ui is not None:
            subprocess.run(f"taskkill /PID {ui.pid} /T /F", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
