"""Очі агента (AH-230): кадр із камери, знімок дашборда Home Assistant і вікна Mozok — лише з дозволу власника.

Три інструменти MCP, кожен — дія з підтвердженням: власник бачить у запиті, що саме побачить агент, і може дозволити раз,
на час або назавжди для цієї ж камери, дашборда чи вікна. Знімок робиться в мить дозволу.

  camera_look     кадр камери через Home Assistant (`/api/camera_proxy`), зменшений;
  dashboard_look  сторінка дашборда в окремому невидимому Edge: профіль тимчасовий, сховище сторінок — у пам'яті, вхід — токен Mozok,
                  який живе лише в пам'яті цього браузера. Керування — трубою, а не портом: інші програми до нього не дістануться;
  window_look     вікно Mozok на цьому комп'ютері, навіть перекрите іншими (PrintWindow). Для чужих вікон є Znimok зі своїм дозволом.

Зображення ніде не записується: лежить у пам'яті ядра TTL секунд і йде агентові разом із відповіддю на виклик або на
`approval_status`/`approval_wait` (`attach`) — лише тому, хто просив: номер запиту видно в журналі дій усім агентам.
У запиті й журналі — лише слова й одноразовий номер.
"""
from __future__ import annotations
import base64
import ctypes
import json
import os
import pathlib
import queue
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from . import home
from .actions import ORIGIN
from .home import HomeError, link

TTL, KEEP, MAX_BYTES = 600, 8, 4_000_000
GRAB = 8                       # с на знімок вікна: завислу програму Windows чекала б вічно
WIDTHS = {"wide": 1280, "phone": 412}
MAX_HEIGHT = 2600
WAIT_PAGE, SETTLE = 30.0, 2.5
SENT = "Зображення отримає агент, а з ним — і сервіс його моделі. Mozok його не зберігає."
SENT_BOARD = "Якщо на дашборді є камери, їх теж буде видно. " + SENT
SENT_WINDOW = "Видно буде все, що відкрито у вікні: розмови з іншими агентами, термінали, коди. " + SENT
_PIC = re.compile(r"\bpic_[0-9a-f]{32}\b")

MCP_TOOLS: dict[str, dict] = {
    "camera_look": {"description": "Подивитись: один кадр із камери дому (entity — camera.…, пошук — ha_states з domain=camera). Потребує дозволу власника. "
                                   "Кадр прийде зображенням у відповіді або, після дозволу, у відповіді approval_wait.", "params": {"entity": "string"}},
    "dashboard_look": {"description": "Подивитись: знімок дашборда Home Assistant, як його бачить людина. dashboard — адреса з його посилання (без неї — головний), "
                                      "view — адреса вкладки, size — wide чи phone. Потребує дозволу власника; зображення — як у camera_look.",
                       "params": {"dashboard": "string?", "view": "string?", "size": "string?"}},
    "window_look": {"description": "Подивитись: знімок вікна Mozok на цьому комп'ютері, яким воно є зараз. Потребує дозволу власника; зображення — як у camera_look. "
                                   "Інші вікна Mozok не знімає.", "params": {}},
}


class EyesError(Exception):
    """Відмова з текстом для агента."""


def _no(text: str):
    raise EyesError(text)


# ---- зображення в пам'яті ----
class Pictures:
    def __init__(self, now=time.time):
        self._now, self._lock, self._items = now, threading.Lock(), {}      # id → (коли, тип, байти, чиє)

    def _sweep(self) -> None:
        old = self._now() - TTL
        for k in [k for k, v in self._items.items() if v[0] < old]:
            del self._items[k]

    def put(self, data: bytes, mime: str, whose: tuple) -> str:
        if len(data) > MAX_BYTES:
            _no("Зображення завелике.")
        pid = "pic_" + secrets.token_hex(16)
        with self._lock:
            self._sweep()
            while len(self._items) >= KEEP:
                self._items.pop(next(iter(self._items)))
            self._items[pid] = (self._now(), mime, data, whose)
        t = threading.Timer(TTL + 5, self._tidy)      # після останнього знімка ніхто не прийде: прибрати самим
        t.daemon = True
        t.start()
        return pid

    def _tidy(self) -> None:
        with self._lock:
            self._sweep()

    def get(self, pid: str, whose: tuple) -> tuple[str, bytes] | None:
        with self._lock:
            self._sweep()
            v = self._items.get(pid)
            return (v[1], v[2]) if v and v[3] == whose else None


pictures = Pictures()
_CARRY = frozenset({*MCP_TOOLS, "approval_status", "approval_wait"})


NOT_YOURS = "Зображення тут немає: його дістає лише той, хто просив, і лише кілька хвилин. Потрібне вам — попросіть своє."


def _asker(facade, actor: str) -> tuple:
    """Хто просив подивитись: розмова Mozok (її ключ звірено) або названий клієнт. Після схвалення `actor` уже з припискою
    «дозволив …», тож і розмова, і ім'я — із запису запиту. Запис без поля розмови (старішої версії) — нікому."""
    origin = ORIGIN.get() or {}
    if origin.get("approval"):
        rec = facade.gateway.approvals.get(origin["approval"])
        return ("nobody",) if "chat" not in rec else ("chat", rec["chat"]) if rec["chat"] else ("client", rec["actor"])
    if origin.get("chat"):
        return ("chat", origin["chat"])
    return ("client", actor.removesuffix(" (сталий дозвіл)").removesuffix(" (тимчасовий дозвіл)"))


def attach(tool: str, out: dict, chat: str, actor: str) -> list[dict]:
    """Блоки зображень MCP до відповіді на виклик `tool`: лише для своїх інструментів і стану запиту й лише тому, хто просив."""
    if tool.removeprefix("mozok_") not in _CARRY or not isinstance(out, dict):
        return []
    text = out.get("result")
    if isinstance(text, dict):
        text = text.get("result")
    m = _PIC.search(text) if isinstance(text, str) else None
    if not m:
        return []
    got = pictures.get(m[0], ("chat", chat) if chat else ("client", actor))
    return [{"type": "image", "data": base64.b64encode(got[1]).decode("ascii"), "mimeType": got[0]} if got else {"type": "text", "text": NOT_YOURS}]


# ---- перевірка запиту ----
def _s(args: dict, key: str) -> str:
    v = args.get(key)
    if v is None:
        return ""
    if not isinstance(v, str) or len(v) > 120:
        _no(f"Параметр «{key}»: короткий рядок.")
    return v.strip()


def _panels() -> dict:
    """Дашборди: адреса → назва. Інших сторінок HA (налаштування, журнал) агент так не відкриє."""
    try:
        rows = link.ws({"type": "get_panels"})[0]
    except HomeError as e:
        raise EyesError(str(e)) from None
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")
    return {k: str((v or {}).get("title") or k) for k, v in (rows or {}).items() if (v or {}).get("component_name") in ("lovelace", "energy", "home")}


def _camera(eid: str) -> dict:
    if not re.fullmatch(r"camera\.[a-z0-9_]{1,200}", eid):
        _no("Параметр «entity»: потрібна камера, наприклад camera.yard.")
    try:
        row = next((s for s in link.states() if s["entity_id"] == eid), None)
    except HomeError as e:
        raise EyesError(str(e)) from None
    except Exception:                       # noqa: BLE001
        _no("Home Assistant не відповідає.")
    if row is None:
        _no(f"Камери {eid} немає. Пошук — ha_states з domain=camera.")
    if row.get("state") == "unavailable":
        _no(f"Камера {eid} зараз недоступна.")
    return row


def mcp_plan(_facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    if tool == "camera_look":
        eid = _s(args, "entity").lower()
        row = _camera(eid)
        name = str((row.get("attributes") or {}).get("friendly_name") or eid)
        return {"entity": eid}, "confirm", "Показати агентові кадр із камери", f"{name} ({eid})", SENT
    if tool == "dashboard_look":
        path, view, size = _s(args, "dashboard").strip("/"), _s(args, "view"), _s(args, "size") or "wide"
        if "/" in path and not view:
            path, view = path.split("/", 1)
        if size not in WIDTHS:
            _no("Параметр «size»: wide або phone.")
        if view and not re.fullmatch(r"[\w-]{1,64}", view):
            _no("Параметр «view»: адреса вкладки з посилання дашборда.")
        panels = _panels()
        path = path or ("lovelace" if "lovelace" in panels else "home")
        if path not in panels:
            _no("Такого дашборда немає. Є: " + ", ".join(sorted(panels)[:40]) + ".")
        return ({"dashboard": path, "view": view, "size": size}, "confirm", "Показати агентові дашборд Home Assistant",
                f"{panels[path]} (/{path}{'/' + view if view else ''})", SENT_BOARD)
    if tool == "window_look":
        return {}, "confirm", "Показати агентові вікно Mozok", "вікно на цьому комп'ютері, яким воно буде в мить дозволу", SENT_WINDOW
    _no(f"Інструмента «{tool}» немає.")


def mcp_rule(tool: str, clean: dict, title: str, target: str) -> dict | None:
    """Сталий дозвіл — рівно на цю камеру чи вкладку дашборда. На вікно його немає: щоразу в ньому відкрито щось інше."""
    if tool == "window_look":
        return None
    what = clean.get("entity") or f"{clean.get('dashboard', '')}/{clean.get('view', '')}".strip("/")
    return {"key": f"{tool}:{what}", "title": title, "target": target}


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    if tool == "camera_look":
        data, mime = camera(args["entity"])
        what = f"кадр камери {args['entity']}"
    elif tool == "dashboard_look":
        data, mime = dashboard(args["dashboard"], args["view"], args["size"])
        what = f"дашборд /{args['dashboard']}{'/' + args['view'] if args['view'] else ''}"
    elif tool == "window_look":
        data, mime = window()
        what = "вікно Mozok"
    else:
        _no(f"Інструмента «{tool}» немає.")
    pid = pictures.put(data, mime, _asker(facade, actor))
    facade.journal.add(actor, "eyes.look", True, f"Зроблено знімок для агента: {what}")
    return f"Готово: {what}. Зображення {pid} — у цій відповіді (або у відповіді approval_status), доступне {TTL // 60} хв. Немає зображення — ваш клієнт MCP їх не показує."


# ---- камера ----
def _kind(data: bytes) -> str | None:
    return "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


def camera(eid: str) -> tuple[bytes, str]:
    path = f"/api/camera_proxy/{urllib.parse.quote(eid)}?width=1280&height=720"

    def call(url, tok):
        req = urllib.request.Request(url + path, headers={"Authorization": "Bearer " + tok})
        with home._open(req, timeout=25) as r:      # без переходів на інші адреси: токен лише для HA
            return r.read(MAX_BYTES + 1)
    try:
        data = link._with_token(call, 25)
    except HomeError as e:
        raise EyesError(str(e)) from None
    except urllib.error.HTTPError as e:
        _no(f"Камера не віддала кадр (код {e.code}).")
    except Exception:                       # noqa: BLE001
        _no("Камера не віддала кадр: Home Assistant не відповідає.")
    kind = _kind(data)
    if kind is None:
        _no("Камера віддала не зображення.")
    return data, kind


# ---- дашборд ----
def edge() -> str | None:
    if sys.platform != "win32":
        return None
    import winreg
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            p = winreg.QueryValue(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")
            if p and pathlib.Path(p).is_file():
                return p
        except OSError:
            pass
    return None


class Browser:
    """Невидимий Edge, яким керує лише цей процес: команди йдуть успадкованою трубою, порту немає."""

    def __init__(self, exe: str, width: int):
        import msvcrt
        _sweep_dirs()
        self.dir = tempfile.mkdtemp(prefix=_DIR)
        self.proc, self._n, self._q, self._ends = None, 0, queue.Queue(), []
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        try:
            handles = [msvcrt.get_osfhandle(in_r), msvcrt.get_osfhandle(out_w)]
            for h in handles:
                os.set_handle_inheritable(h, True)
            si = subprocess.STARTUPINFO()
            si.lpAttributeList = {"handle_list": handles}
            self.proc = subprocess.Popen(
                [exe, "--headless=new", "--remote-debugging-pipe", f"--remote-debugging-io-pipes={handles[0]},{handles[1]}",
                 f"--user-data-dir={self.dir}", f"--window-size={width},900", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                 "--disable-sync", "--disable-background-networking", "--mute-audio", "--hide-scrollbars", "about:blank"],
                startupinfo=si, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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

    def close(self) -> None:
        try:
            self.cmd("Browser.close", timeout=3)
            self.proc.wait(3)
        except Exception:                   # noqa: BLE001
            self.proc.kill()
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
    """Дочірні процеси Edge відпускають файли не одразу, тож прибираємо без поспіху й не затримуючи відповідь."""
    for _ in range(tries):
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.exists(folder):
            return
        time.sleep(1)


def _sweep_dirs(age: float = 600) -> None:
    """Теки, що лишились після збою чи вимкнення ядра посеред знімка."""
    for d in pathlib.Path(tempfile.gettempdir()).glob(_DIR + "*"):
        try:
            if d.is_dir() and time.time() - d.stat().st_mtime > age:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


# Дашборд намальовано: оболонка HA є, завантажувача немає, вкладка має вміст. Форма входу — токен не прийнято.
_READY = """(()=>{const walk=(r,f)=>{for(const e of r.querySelectorAll('*')){const t=f(e);if(t)return t;if(e.shadowRoot){const x=walk(e.shadowRoot,f);if(x)return x}}};
if(document.querySelector('ha-authorize')||location.pathname.startsWith('/auth/'))return 'login';
return walk(document,e=>['HUI-VIEW','HUI-SECTIONS-VIEW','HUI-MASONRY-VIEW','HUI-PANEL-VIEW','HUI-ERROR-CARD','HA-PANEL-ENERGY','HUI-CARD'].includes(e.tagName)&&e.getBoundingClientRect().height>40?'ready':'')||'wait'})()"""
_HEIGHT = """(()=>{let h=document.documentElement.scrollHeight;const walk=r=>{for(const e of r.querySelectorAll('*')){if(e.scrollHeight>h&&e.clientHeight>300)h=e.scrollHeight;if(e.shadowRoot)walk(e.shadowRoot)}};walk(document);return h})()"""
_one = threading.Lock()
_DIR = "mozok-eyes-"


def dashboard(path: str, view: str, size: str) -> tuple[bytes, str]:
    exe = edge()
    if exe is None:
        _no("Для знімка дашборда потрібен Microsoft Edge, а його на цьому комп'ютері немає.")
    if not _one.acquire(timeout=10):
        _no("Попередній знімок дашборда ще робиться. Спробуйте за хвилину.")
    try:
        got: list = []
        try:                                # прострочений токен оновиться тут
            link._with_token(lambda url, tok: (home.request(url, tok, "GET", "/api/", None, 20), got.append((url, tok))), 20)
        except (HomeError, urllib.error.HTTPError):
            raise
        except Exception:                   # noqa: BLE001
            _no("Home Assistant не відповідає.")
        url, tok = got[-1]
        return _shoot(exe, url, tok, path, view, WIDTHS[size])
    except HomeError as e:
        raise EyesError(str(e)) from None
    except urllib.error.HTTPError as e:
        _no(f"Home Assistant не прийняв вхід Mozok для перегляду дашборда (код {e.code}).")
    except TimeoutError:
        _no("Сторінка дашборда не відповіла вчасно.")
    except (OSError, ValueError, KeyError):
        _no("Знімок дашборда не вдався: браузер не відповів.")
    finally:
        _one.release()


def _shoot(exe: str, url: str, tok: str, path: str, view: str, width: int) -> tuple[bytes, str]:
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
    b = Browser(exe, width)
    guard = threading.Timer(WAIT_PAGE + 60, b.proc.kill)      # остання межа: Edge, що не читає труби, тримав би нас вічно
    guard.daemon = True
    guard.start()
    try:
        room = b.cmd("Target.createBrowserContext")["browserContextId"]      # як InPrivate: сховище сторінок — лише в пам'яті
        target = b.cmd("Target.createTarget", url="about:blank", browserContextId=room)["targetId"]
        s = b.cmd("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        js = lambda text: (b.cmd("Runtime.evaluate", s, expression=text, returnByValue=True).get("result") or {}).get("value")      # noqa: E731
        keys = json.dumps({"access_token": tok, "token_type": "Bearer", "expires_in": 1800, "expires": int(time.time() * 1000) + 1_700_000,
                           "hassUrl": origin, "clientId": origin + "/", "refresh_token": ""})
        b.cmd("Page.enable", s)
        # Токен — лише сторінкам самого Home Assistant: вбудовані в дашборд чужі сторінки цього не отримають.
        b.cmd("Page.addScriptToEvaluateOnNewDocument", s, source=f"if(location.origin==={json.dumps(origin)})localStorage.setItem('hassTokens',{json.dumps(keys)})")
        shape = lambda h: b.cmd("Emulation.setDeviceMetricsOverride", s, width=width, height=h, deviceScaleFactor=1, mobile=width < 600)      # noqa: E731
        shape(900)
        b.cmd("Page.navigate", s, url=f"{origin}/{urllib.parse.quote(path)}{'/' + urllib.parse.quote(view) if view else ''}")
        end, state = time.monotonic() + WAIT_PAGE, "wait"
        while state != "ready" and time.monotonic() < end:
            time.sleep(0.4)
            state = js(_READY)
            if state == "login":
                _no("Home Assistant не прийняв вхід Mozok для перегляду дашборда.")
        if state != "ready":
            _no("Дашборд не відкрився за пів хвилини.")
        time.sleep(SETTLE)
        shape(max(900, min(MAX_HEIGHT, int(js(_HEIGHT) or 900))))      # уся вкладка, а не лише верх
        time.sleep(1.0)
        if js("location.origin") != origin:
            _no("Дашборд перейшов на іншу адресу. Знімка немає.")
        return base64.b64decode(b.cmd("Page.captureScreenshot", s, format="jpeg", quality=80)["data"]), "image/jpeg"
    finally:
        guard.cancel()
        b.close()


# ---- вікно ----
def png(width: int, height: int, bgra: bytes) -> bytes:
    """PNG без сторонніх бібліотек."""
    row, out = width * 4, bytearray()
    for y in range(height):
        line = bgra[y * row:(y + 1) * row]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = line[2::4], line[1::4], line[0::4]
        out += b"\0" + rgb
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))      # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(bytes(out), 6)) + part(b"IEND", b"")


def _find(exe: str = "mozok.exe") -> int | None:
    """Найбільше видиме вікно програми; згорнуте теж рахується (мінус перед номером — згорнуте)."""
    from ctypes import wintypes as w
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    found = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(h, _):
        if u.IsWindowVisible(w.HWND(h)):
            pid = w.DWORD()
            u.GetWindowThreadProcessId(w.HWND(h), ctypes.byref(pid))
            p = k.OpenProcess(0x1000, False, pid.value)
            if p:
                name, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
                if k.QueryFullProcessImageNameW(p, 0, name, ctypes.byref(n)) and name.value.rsplit("\\", 1)[-1].lower() == exe:
                    r = w.RECT()
                    u.GetWindowRect(w.HWND(h), ctypes.byref(r))
                    found.append(((r.right - r.left) * (r.bottom - r.top), bool(u.IsIconic(w.HWND(h))), h))
                k.CloseHandle(p)
        return True
    u.EnumWindows(each, 0)
    if not found:
        return None
    small = [f for f in found if f[1]]
    if max(found)[0] < 200_000:             # лишились тільки дрібні віконця (голос, підказка) або згорнуте
        return -small[0][2] if small else None
    area, icon, h = max(found)
    return -h if icon else h


def window(exe: str = "mozok.exe") -> tuple[bytes, str]:
    """Знімок в окремому потоці: завислу програму PrintWindow чекає без межі, а чекати мав би потік власника."""
    if sys.platform != "win32":
        _no("Знімок вікна працює лише у Windows.")
    got: queue.Queue = queue.Queue()

    def work():
        try:
            got.put(_window(exe))
        except BaseException as e:          # noqa: BLE001
            got.put(e)
    threading.Thread(target=work, name="eyes-window", daemon=True).start()
    try:
        out = got.get(timeout=GRAB)
    except queue.Empty:
        _no("Вікно Mozok не відповідає.")
    if isinstance(out, BaseException):
        raise out
    return out


def _window(exe: str) -> tuple[bytes, str]:
    from ctypes import wintypes as w
    u = ctypes.WinDLL("user32")
    u.SetThreadDpiAwarenessContext.restype, u.SetThreadDpiAwarenessContext.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    was = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))      # інакше на масштабі 150 % знімок був би обрізаний
    try:
        h = _find(exe)
        if h is None:
            _no("Вікно Mozok закрите. Попросіть власника відкрити його.")
        if h < 0:
            _no("Вікно Mozok згорнуте. Попросіть власника розгорнути його.")
        if u.IsHungAppWindow(w.HWND(h)):
            _no("Вікно Mozok не відповідає.")
        r = w.RECT()
        u.GetWindowRect(w.HWND(h), ctypes.byref(r))
        size, data = _grab(h, r.right - r.left, r.bottom - r.top)
        body = data[size[0] * 4 * (size[1] // 6):]                   # без заголовка вікна: його малює сама Windows
        if len({body[i:i + 3] for i in range(0, len(body) - 3, 4 * 97)}) < 4:
            _no("Вікно Mozok не дало знімка: екран заблоковано або вікно ще не намальоване.")
        return png(*size, data), "image/png"
    finally:
        if was:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(was))


def _grab(h: int, width: int, height: int, limit: int = 1600) -> tuple[tuple[int, int], bytes]:
    from ctypes import wintypes as w
    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    for fn, res, args in ((u.GetDC, w.HDC, [w.HWND]), (u.ReleaseDC, ctypes.c_int, [w.HWND, w.HDC]), (u.PrintWindow, w.BOOL, [w.HWND, w.HDC, w.UINT]),
                          (g.CreateCompatibleDC, w.HDC, [w.HDC]), (g.CreateCompatibleBitmap, w.HBITMAP, [w.HDC, ctypes.c_int, ctypes.c_int]),
                          (g.SelectObject, w.HGDIOBJ, [w.HDC, w.HGDIOBJ]), (g.DeleteObject, w.BOOL, [w.HGDIOBJ]), (g.DeleteDC, w.BOOL, [w.HDC]),
                          (g.SetStretchBltMode, ctypes.c_int, [w.HDC, ctypes.c_int]), (g.SetBrushOrgEx, w.BOOL, [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]),
                          (g.StretchBlt, w.BOOL, [w.HDC] + [ctypes.c_int] * 4 + [w.HDC] + [ctypes.c_int] * 4 + [w.DWORD]),
                          (g.GetDIBits, ctypes.c_int, [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT])):
        fn.restype, fn.argtypes = res, args
    k = min(1.0, limit / max(width, height, 1))
    tw, th = max(1, round(width * k)), max(1, round(height * k))
    dc = u.GetDC(None)
    full, out = g.CreateCompatibleDC(dc), g.CreateCompatibleDC(dc)
    b1, b2 = g.CreateCompatibleBitmap(dc, width, height), g.CreateCompatibleBitmap(dc, tw, th)
    o1, o2 = g.SelectObject(full, b1), g.SelectObject(out, b2)
    try:
        if not u.PrintWindow(h, full, 2):   # 2 — PW_RENDERFULLCONTENT: інакше WebView2 був би чорним
            _no("Вікно Mozok не дало знімка.")
        g.SetStretchBltMode(out, 4)         # HALFTONE: дрібний текст лишається читабельним
        g.SetBrushOrgEx(out, 0, 0, None)
        g.StretchBlt(out, 0, 0, tw, th, full, 0, 0, width, height, 0x00CC0020)
        g.SelectObject(out, o2)
        head = struct.pack("<IiiHHIIiiII", 40, tw, -th, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(tw * th * 4)
        if g.GetDIBits(dc, b2, 0, th, buf, ctypes.create_string_buffer(head, 40), 0) != th:
            _no("Вікно Mozok не дало знімка.")
        return (tw, th), buf.raw
    finally:
        g.SelectObject(full, o1)
        for x in (b1, b2):
            g.DeleteObject(x)
        g.DeleteDC(full), g.DeleteDC(out)
        u.ReleaseDC(None, dc)


# ---- щоб дозвіл не обходили випадково ----
def hide_keys(text):
    """Прибрати з виведеного шаблоном тексту ключі камер (`access_token`, `entity_picture`): з ними кадр можна взяти без
    запиту. Це не стіна від агента з командним рядком — лише щоб ключ не потрапив до нього сам собою."""
    if not isinstance(text, str) or not re.search(r"[0-9a-f]{40}", text):
        return text
    try:
        keys = {str((s.get("attributes") or {}).get("access_token") or "") for s in link.states(0) if s["entity_id"].startswith(("camera.", "image."))}
    except Exception:                       # noqa: BLE001
        keys = set()
    for key in keys - {""}:
        text = text.replace(key, "…")
    return re.sub(r"(/api/(?:camera|image)_proxy(?:_stream)?/[^\s\"'?]+\?token=)[0-9a-f]+", r"\1…", text)
