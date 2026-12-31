"""Чиста машина (AH-220): встановлений Mozok від першого запуску до робочого «Огляду».

    python -X utf8 core/tools/clean_run.py --out <тека для знімків>

Лише для одноразової Windows (раннер GitHub, Windows Sandbox): там, де Mozok уже має дані, скрипт відмовляється.
Перед ним інсталятор уже має відпрацювати (scripts/signing.ps1 -Install).

Що робить: запускає справжній mozok.exe, у його вікні тими самими кнопками, що й людина, вибирає роль сервера, проходить крок
«Home Assistant» (замість дому — вигаданий, demo_home.py), чекає живого «Огляду», перезапускає застосунок і
звіряє, що все на місці, а тоді виходить і видаляє його. Вікном керує через порт налагодження WebView2. Сам Mozok
такий порт відкрити не дасть (scrub_env в оболонці), тому тут його вмикає політика Windows — її може поставити лише
адміністратор, і наприкінці вона знімається.
"""
from __future__ import annotations
import argparse
import base64
import json
import os
import pathlib
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import winreg

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import demo_home  # noqa: E402

LOCAL = pathlib.Path(os.environ["LOCALAPPDATA"])
APP, DATA = LOCAL / "Mozok", LOCAL / "MozokData"
CORE, DEBUG, HOME = 8787, 9222, 18123
POLICY = r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
_NW = 0x08000000


class Failed(Exception):
    pass


def until(what: str, fn, seconds: float, every: float = 0.5):
    """Чекати, доки fn поверне щось правдиве. Помилки зв'язку — теж «ще ні»."""
    end, last = time.time() + seconds, None
    while time.time() < end:
        try:
            if v := fn():
                return v
        except (OSError, ValueError, KeyError, StopIteration) as e:
            last = e
        time.sleep(every)
    raise Failed(f"не дочекались за {seconds:g} с: {what}" + (f" ({last!r})" if last else ""))


def step(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def policy(on: bool) -> None:
    key = winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, POLICY, 0, winreg.KEY_SET_VALUE)
    with key:
        if on:
            winreg.SetValueEx(key, "mozok.exe", 0, winreg.REG_SZ, f"--remote-debugging-port={DEBUG}")
        else:
            winreg.DeleteValue(key, "mozok.exe")


def task() -> str:
    """Опис задачі Windows «Mozok», порожньо — її немає."""
    r = subprocess.run(["schtasks", "/query", "/tn", "Mozok", "/xml"], capture_output=True, text=True, errors="replace", creationflags=_NW)
    return r.stdout if r.returncode == 0 else ""


def api(path: str):
    """Читання зі справжнього ядра: токен — з теки даних, як у самої оболонки."""
    token = (DATA / "state" / "api_token").read_text(encoding="ascii").strip()
    r = urllib.request.Request(f"http://127.0.0.1:{CORE}{path}", headers={"Authorization": "Bearer " + token, "Accept-Language": "uk"})
    with urllib.request.urlopen(r, timeout=10) as f:
        return json.load(f)


def running() -> list[str]:
    """Процеси, запущені з теки встановлення."""
    ps = f"Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -like '{APP}\\*' }} | ForEach-Object {{ $_.Name }}"
    return subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, creationflags=_NW).stdout.split()


class Window:
    """Вікно Mozok через порт налагодження: натиснути, вписати, прочитати."""

    def __init__(self):
        from websockets.sync.client import connect

        def page():
            with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG}/json", timeout=5) as f:
                return next(t for t in json.load(f) if t.get("type") == "page" and "tauri" in t.get("url", ""))
        self.ws = connect(until("вікно Mozok", page, 60)["webSocketDebuggerUrl"], max_size=64 << 20)
        self.n = 0

    def cmd(self, method: str, **params) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv(timeout=30))
            if m.get("id") == self.n:
                if "error" in m:
                    raise Failed(f"{method}: {m['error']}")
                return m.get("result") or {}

    def js(self, expr: str):
        r = self.cmd("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if r.get("exceptionDetails"):
            raise Failed(f"помилка на сторінці: {r['exceptionDetails'].get('exception', {}).get('description')}")
        return (r.get("result") or {}).get("value")

    def text(self) -> str:
        return self.js("document.body.innerText") or ""

    def click(self, label: str, seconds: float = 20) -> None:
        """Натиснути видиму кнопку, у назві якої є label."""
        find = ("(() => { const b = [...document.querySelectorAll('button')].find(b => b.offsetParent && !b.disabled && "
                f"(b.innerText + ' ' + (b.getAttribute('aria-label') || '')).includes({json.dumps(label)})); if (!b) return false; b.click(); return true; }})()")
        until(f"кнопка «{label}»", lambda: self.js(find), seconds)

    def fill(self, selector: str, value: str) -> None:
        """Вписати як з клавіатури: поле у фокусі, текст — подією введення."""
        until(f"поле {selector}", lambda: self.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return false; e.focus(); e.select(); return true; }})()"), 20)
        self.cmd("Input.insertText", text=value)

    def shot(self, path: pathlib.Path) -> None:
        path.write_bytes(base64.b64decode(self.cmd("Page.captureScreenshot", format="png")["data"]))


def start() -> subprocess.Popen:
    return subprocess.Popen([str(APP / "mozok.exe")])


def quit_app(proc: subprocess.Popen, w: Window) -> None:
    """Вийти так, як це робить кнопка «Вийти»: оболонка сама зупиняє ядро."""
    try:
        w.cmd("Runtime.evaluate", expression="window.__TAURI_INTERNALS__.invoke('quit_all')")
    except Exception:                          # noqa: BLE001 — вікно зникає посеред відповіді
        pass
    try:
        proc.wait(40)
    except subprocess.TimeoutExpired:
        raise Failed("застосунок не вийшов за 40 с") from None
    until("усі процеси Mozok зникли", lambda: not running(), 20)


def run(out: pathlib.Path) -> None:
    window: list[Window] = []
    home = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / "demo_home.py"), "--port", str(HOME)])
    policy(True)
    proc = None
    try:
        until("вигаданий дім", lambda: socket.create_connection(("127.0.0.1", HOME), 1).close() or True, 30)
        step("перший запуск")
        proc = start()
        window.append(w := Window())
        def ukrainian() -> bool:             # сторінка, що саме відкривається, може записати свої налаштування поверх: повторюємо
            if "Що робитиме цей комп'ютер?" in w.text():
                return True
            # доки замість сторінки ще порожній документ, localStorage недоступний: спробуємо за мить
            w.js("try { localStorage.setItem('cc.prefs', JSON.stringify({lang: 'uk', anim: 'off'})); setTimeout(() => location.reload(), 50) } catch {}")
            return False
        until("питання про роль", ukrainian, 90, 4)
        w.shot(out / "0-role.png")
        if (DATA / "state").exists():
            raise Failed("ядро запустилось раніше, ніж людина вибрала роль")
        w.click("Веде дім")
        until("ядро відповідає", lambda: api("/api/v1/setup")["steps"], 120, 1)
        until("майстер відкрився сам", lambda: "Home Assistant" in (t := w.text()) and "Агент проведе вас по кроках" in t, 60)
        w.shot(out / "1-wizard.png")
        home_step = lambda: next(s for s in api("/api/v1/setup")["steps"] if s["id"] == "home")      # noqa: E731
        if home_step()["state"] != "todo":
            raise Failed(f"на чистій машині дім уже «{home_step()['state']}»")

        step("під'єднання дому")
        if not w.js("!!document.querySelector('input[placeholder^=\"http://homeassistant\"]')"):
            w.click("Ще не під'єднано")
        w.click("Вставити токен")
        w.fill('input[placeholder^="http://homeassistant"]', f"http://127.0.0.1:{HOME}")
        w.fill('input[type="password"]', "wrong-token")
        w.click("Перевірити й під'єднати")
        until("хибний токен — зрозуміла відмова", lambda: w.js("!!document.querySelector('[role=alert]')?.innerText"), 30)
        w.fill('input[type="password"]', demo_home.TOKEN)
        w.click("Перевірити й під'єднати")
        until("крок «Home Assistant» готовий", lambda: home_step()["state"] == "done", 30)
        w.shot(out / "2-home.png")
        if demo_home.TOKEN in (DATA / "config.yaml").read_text(encoding="utf-8"):
            raise Failed("токен опинився в config.yaml")

        step("запуск разом із Windows")
        if task():
            raise Failed("задача «Mozok» є ще до того, як людина її попросила")
        if not w.js("[...document.querySelectorAll('button')].some(b => b.innerText.trim() === 'Увімкнути')"):
            w.click("Запуск разом із Windows")
        w.click("Увімкнути")
        until("Windows прийняла задачу", lambda: str(APP / "mozok.exe").lower() in task().lower(), 30)
        until("крок «Запуск разом із Windows» готовий", lambda: next(s for s in api("/api/v1/setup")["steps"] if s["id"] == "autostart")["state"] == "done", 60, 2)
        w.shot(out / "2b-autostart.png")

        step("огляд")
        w.click("Огляд")
        until("Огляд бачить дім", lambda: sees_home(w), 90)
        w.shot(out / "3-overview.png")

        step("перезапуск застосунку")
        quit_app(proc, w)
        window.clear()
        subprocess.run(["schtasks", "/run", "/tn", "Mozok"], check=True, capture_output=True, creationflags=_NW)
        time.sleep(15)
        if running():
            raise Failed("сторож підняв Mozok після свідомого виходу")
        proc = start()
        until("ядро відповідає знову", lambda: home_step()["state"] == "done", 120, 1)
        window.append(w := Window())
        until("Огляд після перезапуску", lambda: sees_home(w), 90)
        crash = DATA / "state" / "core_crash.json"
        if crash.exists():
            raise Failed("ядро падало: " + crash.read_text(encoding="utf-8")[:2000])
        w.shot(out / "4-again.png")
        quit_app(proc, w)
        window.clear()
        proc = None

        step("видалення")
        subprocess.run([str(APP / "uninstall.exe"), "/S"], check=True, timeout=120)
        def left() -> list[str]:                 # shell.json — вибір ролі: як і дані, лишається, доки людина не попросить стерти
            return [n for p in APP.rglob("*") if (n := str(p.relative_to(APP))) != "shell.json"]
        try:
            until("файлів програми немає", lambda: not left(), 60)
        except Failed as e:
            raise Failed(f"{e}; лишилось: {len(left())}: {left()[:20]}") from None
        if task():
            raise Failed("після видалення програми лишилась задача Windows «Mozok»")
        if not (DATA / "config.yaml").is_file():
            raise Failed("видалення програми стерло дані користувача")
        step("усе гаразд")
    except BaseException:
        for w in window:
            try:
                w.shot(out / "failed.png")
                print("--- на екрані ---\n" + w.text()[:3000], flush=True)
            except Exception as e:             # noqa: BLE001
                print("знімок не вдався:", repr(e))
        for log in sorted((DATA / "logs").glob("*.log")):
            print(f"--- {log.name} ---\n" + "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]), flush=True)
        raise
    finally:
        policy(False)
        home.kill()
        if proc is not None and proc.poll() is None:
            proc.kill()


def sees_home(w) -> bool:
    """Чи каже «Огляд», що дім відповідає. Картка згорнута, поки в ній усе гаразд, — розгортаємо."""
    w.js("[...document.querySelectorAll('button.card-head[aria-expanded=false]')].find(b => b.innerText.includes('Home Assistant'))?.click()")
    return "Home Assistant відповідає" in w.text()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=pathlib.Path, required=True)
    o = p.parse_args()
    if not (os.environ.get("GITHUB_ACTIONS") or os.environ.get("USERNAME") == "WDAGUtilityAccount"):
        sys.exit("Лише для одноразової Windows: раннер GitHub або Windows Sandbox.")
    if DATA.exists() or not (APP / "mozok.exe").is_file():
        sys.exit("Потрібен щойно встановлений Mozok без даних.")
    o.out.mkdir(parents=True, exist_ok=True)
    try:
        run(o.out)
    except Failed as e:
        sys.exit(f"ПРОВАЛ: {e}")


if __name__ == "__main__":
    main()
