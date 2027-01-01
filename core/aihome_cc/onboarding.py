"""Майстер першого запуску (AH-183): перелік кроків від агента до повністю налаштованого дому.

Хто що робить. Розмову веде агент, показує й натискає людина, а «готово» ставить ЛИШЕ перевірка ядра: агент не може
оголосити крок зробленим. Стан кроків не зберігається, а щоразу визначається наново, тож перерваний майстер продовжується
з того місця, де справи стоять насправді. Зберігаються лише рішення людини: що пропустити, чи сховати майстер.

Токени вводять у поля Mozok і вони йдуть у сховище облікових даних Windows. Ні стан, ні інструменти агента їх не містять.
Перший крок (агент) навмисно обходиться без ШІ: доки в Claude Code чи Codex не ввійшли, допомагати нема кому.
"""
from __future__ import annotations
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import threading
import time
from xml.sax.saxutils import escape

from . import beat as beat_mod
from . import ha_tools, paths, safe_json, setup_agent, setup_linux
from .agent_cli import codex_exe
from .agents import AgentError, _claude_exe
from .assistant import AssistantError, FOLDER
from .browser import open_page
from .demo_try import DemoTry, sweep
from .extensions import ext
from .home import HomeError, link
from .os_process import NO_WINDOW
from .telegram import TelegramError
from .tg_pair import Pairing, same_bot
from .vmware import VmError, Vmware

STATE = paths.STATE / "setup.json"
TASK = "Mozok"
WINDOWS = os.name == "nt"

# id → (назва, навіщо, чи необов'язковий)
STEPS = {
    "agent": ("Агент", "Далі він допомагатиме з кожним кроком. Працює під вашою підпискою, ключі API не потрібні.", False),
    "home": ("Home Assistant", "Адреса й вхід, з якими Mozok бачить дім.", False),
    "vm": ("Віртуальна машина", "Якщо Home Assistant не відповідатиме, Mozok побачить, що з його машиною у VMware.", True),
    "protect": ("Що небезпечно вмикати", "Реле воріт, насоси, кнопки машини: відмітьте, чого агенти не мають чіпати ніколи.", True),
    "heartbeat": ("Серцебиття", "Home Assistant попередить, якщо Mozok перестане працювати.", False),
    "autostart": ("Запуск разом із Windows", "Windows запускає Mozok після входу й піднімає його після збою.", False),
    "alerts": ("Сповіщення в Telegram", "Окремий чат або канал для проблем удома. Без нього вони приходять у Home Assistant.", True),
    "assistant": ("Помічник у Telegram", "З ним можна говорити з телефону. Ім'я обираєте ви.", True),
}
# Передстартова перевірка (AH-216): те, без чого кроки майстра впираються в незрозумілу помилку.
PREFLIGHT = {"machine": "Комп'ютер", "sandbox": "Пісочниця агентів", "agent": "Агент", "ports": "Порти Mozok", "home": "Зв'язок із Home Assistant", "disk": "Місце на диску", "antivirus": "Антивірус"}
DISK_BAD, DISK_WARN = 1 << 30, 5 << 30          # вільного місця на диску з даними, байт
_RANK = {"ok": 0, "info": 0, "warn": 1, "bad": 2}
_AV_SCRIPT = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "$p=@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | ForEach-Object { $_.displayName });"
              "$r=$null; try { $r=[bool](Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch {};"
              "@{products=$p; realtime=$r} | ConvertTo-Json -Compress")
STORAGE_PAGE = "ms-settings:storagesense"              # «Сховище»: що займає місце на дисках
PROTECTION_PAGE = "windowsdefender://threatsettings"   # сторінка «Захист від вірусів і загроз» у «Безпеці Windows»


def _port_open(port: int) -> bool:
    """Чи слухає хтось цей порт на цьому комп'ютері."""
    try:
        with socket.create_connection(("127.0.0.1", port), 0.5):
            return True
    except OSError:
        return False


class SetupError(Exception):
    """Текст для людини."""


ERRORS = (SetupError, VmError, HomeError, TelegramError, AssistantError, AgentError, ha_tools.HaToolError)


def _exe() -> pathlib.Path:
    return pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Mozok" / "mozok.exe"


def task_xml(exe: str, user: str) -> str:
    """Задача Windows: при вході та кожні 5 хвилин; працює лише в сеансі цього користувача, без прав адміністратора."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Keeps Mozok running: start at logon, restart after a crash.</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger><UserId>{escape(user)}</UserId></LogonTrigger>
    <TimeTrigger><StartBoundary>2026-01-01T00:00:00</StartBoundary><Repetition><Interval>PT5M</Interval></Repetition></TimeTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable><ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(exe)}</Command><Arguments>--hidden --watchdog</Arguments></Exec></Actions>
</Task>"""


class Onboarding:
    def __init__(self, facade, log, vm: Vmware | None = None, run=subprocess.run, path: pathlib.Path = STATE):
        self.facade, self.log, self._run, self._path = facade, log, run, path
        self._port_open, self._open, self._disk = _port_open, getattr(os, "startfile", None), shutil.disk_usage
        self.demo = DemoTry(log, lambda: self._open and open_page)
        self._slow: dict[str, dict] = {}
        self._slow_lock, self._born = threading.Lock(), time.time()
        self._bg = lambda fn: threading.Thread(target=fn, daemon=True, name="setup-check").start()
        self.vm, self.pair = vm or Vmware(), Pairing()
        self._lock = threading.Lock()
        self._memo: dict[str, tuple[float, object]] = {}
        if self._open and vm is None:                   # у тестах і в самому демо — ні
            self._bg(sweep)
        self.terminal: str | None = None                # разовий термінал майстра (встановлення, вхід)
        self.terminal_for = ""                          # чий він: claude, codex, bun
        self._cli_at: dict[str, float] = {}             # коли людина востаннє бралася встановлювати чи входити
        self._codex_ok = False
        self.focus: str | None = None                   # крок, який агент просить відкрити у вікні
        try:
            self.saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.saved = {}

    # ---- рішення людини ----
    def _save(self, **kw) -> None:
        with self._lock:
            self.saved.update(kw)
            self._path.write_text(json.dumps(self.saved, ensure_ascii=False), encoding="utf-8")

    def active(self) -> bool:
        """Чи показувати майстер у меню. Дім, налаштований раніше, він не чіпляє."""
        if self.saved.get("hidden"):
            return False
        return bool(self.saved.get("started")) or not link.configured()

    def _cached(self, key: str, ttl, fn):
        hit = self._memo.get(key)
        if hit and time.time() < hit[0]:
            return hit[1]
        v = fn()
        self._memo[key] = (time.time() + (ttl(v) if callable(ttl) else ttl), v)
        return v

    # ---- перевірки ----
    def _login(self) -> dict:
        """Чи встановлено Claude Code і чи ввійшли. Пошту й назву облікового запису далі не передаємо."""
        def ask():
            place = self._place()
            exe = _claude_exe() if place is None else place.claude()
            if not exe:
                return {"installed": False, "signed_in": False, "plan": ""}
            try:
                if place is None:
                    out = self._run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WINDOW).stdout
                else:
                    out = place.run([exe, "auth", "status"], "", 15)[1]
                d = safe_json.loads(out)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                d = {}
            d = d if isinstance(d, dict) else {}
            return {"installed": True, "silent": not d, "signed_in": bool(d.get("loggedIn")), "plan": str(d.get("subscriptionType") or "")}
        return self._cached("login", lambda v: 600 if v["signed_in"] else 60 if self._codex_ok and not v.get("silent") and not self._busy_with("claude") else 6, ask)

    def _place(self):
        """Служба агентів, коли вони живуть окремо від ядра (AH-321); інакше None."""
        return getattr(getattr(self.facade, "chats", None), "place", None)

    def _no_agents(self) -> bool:
        """Агентів вимкнено в config.yaml (і це не демо з вигаданим агентом): кроки про них робити нема чого."""
        return not (getattr(self.facade, "agents_on", True) or getattr(self.facade, "agents_shown", False))

    def _agent(self) -> dict:
        if self._no_agents():
            return {"state": "na", "detail": getattr(self.facade, "agents_why", "") or "Агентів вимкнено", "installed": False, "signed_in": False, "plan": "", "ready": []}
        return setup_agent.step(self._login(), self._codex()) | ({"by_link": True} if self._place() is not None else {})      # браузера поруч із CLI немає

    def _codex(self) -> dict:
        v = setup_agent.codex_state(self.facade.chats, self._busy_with("codex") or not self._login()["signed_in"])
        self._codex_ok = v["signed_in"]
        return v

    def _busy_with(self, who: str) -> bool:
        return time.time() - self._cli_at.get(who, 0) < 600

    def _chat(self) -> str | None:
        """Розмова майстра, якщо її є кому вести."""
        c = self.facade.chats.chats.get(self.saved.get("chat"))
        if c is None or not self._no_agents() and setup_agent.lost(c.meta.get("provider") or "claude", self._login(), self._codex()):
            return None
        return self.saved["chat"]

    def _home(self) -> dict:
        d = link.describe()
        if not d["configured"]:
            return {"state": "todo", "detail": "Ще не під'єднано"}
        if d.get("refused"):
            return {"state": "error", "detail": d["refused"]}
        if d["admin"] is False:
            return {"state": "error", "detail": "Mozok увійшов як звичайний користувач: автоматизації й оновлення недоступні. Увійдіть адміністратором."}
        return {"state": "done", "detail": " · ".join(x for x in (d["kind_title"] or "Home Assistant", d["version"]) if x)}

    # ---- передстартова перевірка (AH-216) ----
    def _slowly(self, key: str, ttl, fn):
        """Повільна перевірка (мережа, PowerShell) рахується у фоні, а майстер бере останній результат і не чекає.
        Повертає (значення, чи воно вже є). Одночасно — один запуск на ключ, скільки б разів стан не питали."""
        with self._slow_lock:
            hit = self._slow.setdefault(key, {"has": False, "busy": False, "until": 0.0, "value": None})
            due = not hit["busy"] and (not hit["has"] or time.time() >= hit["until"])
            if due:
                hit["busy"] = True

        def work():
            try:
                v = fn()
            except Exception as e:               # noqa: BLE001
                self.log.warning("майстер: перевірка %s: %r", key, e)
                v = None
            with self._slow_lock:
                hit.update(has=True, busy=False, value=v, until=time.time() + (ttl(v) if callable(ttl) else ttl))
        if due:
            self._bg(work)                       # поза замком: у тестах «фон» виконується тут же
        with self._slow_lock:
            return hit["value"], hit["has"]

    def _pf_machine(self) -> dict:
        return self._cached("machine", 600, setup_linux.computer)

    def _pf_sandbox(self) -> dict:
        v, known = self._slowly("sandbox", lambda v: 600 if v and v["state"] == "ok" else 15, lambda: setup_linux.sandbox(self._place().run))
        return dict(v) if v else {"state": "info", "detail": "Не вдалося перевірити" if known else "Перевіряю…"}

    def _pf_agent(self) -> dict:
        return setup_agent.preflight(self._login(), self._codex(), self._place() is not None)

    def _pf_ports(self) -> dict:
        agents, bad, fix, used, starting = self.facade.agents, [], None, ["ядро"], time.time() - self._born < 90
        port = None if self._no_agents() else getattr(agents, "port", None)      # без агентів служба терміналів і не має працювати
        if port:
            if self._cached("host", 10, agents.host_info):
                used.append(f"термінали агентів ({port})")
            elif starting:                       # ядро щойно піднялось: служба терміналів стартує слідом
                return {"state": "info", "detail": "Служба терміналів агентів ще запускається."}
            elif self._port_open(port):
                bad.append(f"Порт {port} зайнятий, але служба терміналів агентів на ньому не відповідає: його тримає інша програма або служба зависла. "
                           "Перезапустіть Mozok; не допоможе — закрийте програму, що тримає порт.")
            else:
                bad.append("Службу терміналів агентів не запущено.")
                fix = {"label": "Запустити", "action": "host_start", "params": {}}
        web = getattr(self.facade, "web", None)
        d = web.describe() if web is not None else {}
        if d.get("enabled") and d.get("listening"):
            used.append(f"доступ із мережі ({d.get('port')})")
        elif d.get("enabled") and d.get("error"):
            bad.append(f"Порт {d.get('port')} для доступу з мережі не відкрився: його тримає інша програма або його зарезервувала система. "
                       "Змініть порт у налаштуваннях доступу з мережі.")
        if bad:                                  # друга проблема — окремим полем: кожен текст перекладається цілим
            return {"state": "bad", "detail": bad[0], **({"note": bad[1]} if len(bad) > 1 else {}), **({"fix": fix} if fix else {})}
        return {"state": "ok", "detail": "Працюють: " + ", ".join(used)}

    def _pf_home(self) -> dict:
        open_step = {"label": "Відкрити крок", "step": "home"}
        if not link.configured():
            return {"state": "info", "detail": "Ще не під'єднано: це другий крок майстра.", "fix": open_step}
        def ping():
            try:
                link.request("GET", "/api/", timeout=4)
                return True
            except Exception:               # noqa: BLE001 — мережа, відмова, зіпсована відповідь: для людини це одне й те саме
                return False
        url = link.describe().get("url") or ""
        alive, known = self._slowly("ha_alive:" + url, 15, ping)      # нова адреса — нова перевірка, а не відповідь про стару
        if not known:
            return {"state": "info", "detail": "Перевіряю зв'язок…"}
        if alive:
            return {"state": "ok", "detail": f"Відповідає: {url}"}
        return {"state": "bad", "detail": f"Не відповідає або відмовляє за адресою {url}. Перевірте, чи працює Home Assistant, чи не змінилась адреса й чи чинний вхід або токен.", "fix": open_step}

    def _pf_disk(self) -> dict:
        try:
            free = self._disk(str(paths.DATA)).free
        except OSError:
            return {"state": "info", "detail": "Не вдалося дізнатись, скільки місця на диску з даними Mozok."}
        gb = f"{free / (1 << 30):.1f}".replace(".", ",")
        fix = {"fix": {"label": "Відкрити «Сховище» Windows", "action": "open_storage", "params": {}}} if self._open else {}
        if free < DISK_BAD:
            return {"state": "bad", "detail": f"На диску з даними Mozok вільно {gb} ГБ: журнали й налаштування можуть не записатись. Звільніть місце.", **fix}
        if free < DISK_WARN:
            return {"state": "warn", "detail": f"На диску з даними Mozok вільно {gb} ГБ: цього мало для копій і журналів. Звільніть місце.", **fix}
        return {"state": "ok", "detail": f"Вільно {gb} ГБ"}

    def _antivirus(self) -> dict | None:
        """Які антивіруси зареєстровані у Windows і чи ввімкнено захист Захисника в реальному часі. None — дізнатись не вдалося."""
        try:
            r = self._run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _AV_SCRIPT], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=25, creationflags=NO_WINDOW)
            d = json.loads(r.stdout or "null")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        if not isinstance(d, dict):
            return None
        raw = d.get("products")
        names = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
        # назви дає система (їх пише встановлена програма): лише друковані знаки, коротко, без повторів
        clean = list(dict.fromkeys("".join(ch for ch in str(n) if ch.isprintable() and ch != "\ufffd")[:60].strip() for n in names if isinstance(n, str)))
        return {"products": [n for n in clean if n][:5], "realtime": d.get("realtime") if isinstance(d.get("realtime"), bool) else None}

    def _pf_antivirus(self) -> dict:
        v, known = self._slowly("antivirus", lambda v: 900 if v else 60, self._antivirus)
        if not known:
            return {"state": "info", "detail": "Перевіряю, який антивірус зареєстровано у Windows…"}
        advice = ("Якщо антивірус блокує Mozok чи агента, додайте теку програми у винятки самі: "
                  "Mozok цього не робить, бо виняток послаблює захист комп'ютера.")
        if not v or (not v["products"] and v["realtime"] is None):
            return {"state": "info", "detail": "Не вдалося дізнатись, який антивірус зареєстровано у Windows. " + advice}
        own = all("defender" in n.lower() for n in v["products"])      # винятки стороннього антивіруса — у його власному вікні
        fix = {"fix": {"label": "Відкрити «Безпека Windows»", "action": "open_protection", "params": {}}} if own and (v["products"] or v["realtime"]) and self._open else {}
        if v["products"]:
            head = "У Windows зареєстровано: " + ", ".join(f"«{n}»" for n in v["products"]) + "."
            if own and v["realtime"] is False:
                head += " Захист у реальному часі вимкнено."
        else:
            head = "Захист Windows у реальному часі ввімкнено." if v["realtime"] else "Windows не показує жодного ввімкненого антивіруса."
        return {"state": "info", "detail": head + " " + advice, **fix}

    def preflight(self) -> dict:
        """Перевірка перед налаштуванням: що завадить крокам майстра. Кожен рядок — стан, пояснення й, де є, виправлення.
        Виправлення лише відкривають крок або запускають дію, яку натиснула людина; нічого не ставиться саме."""
        rows = []
        for pid, title in PREFLIGHT.items():
            if pid == "antivirus" and not WINDOWS:      # перевірка питає Центр безпеки Windows
                continue
            if pid in ("machine", "sandbox") and self._place() is None:      # лише там, де агенти — окрема служба Linux
                continue
            if pid in ("machine", "sandbox", "agent") and self._no_agents():
                continue
            try:
                r = getattr(self, "_pf_" + pid)()
            except Exception as e:               # noqa: BLE001 — одна перевірка не ховає решту
                self.log.warning("майстер: перевірка %s: %r", pid, e)
                r = {"state": "info", "detail": "Не вдалося перевірити"}
            rows.append({"id": pid, "title": title, **r})
        worst = max(rows, key=lambda r: _RANK[r["state"]])["state"]
        return {"state": worst if _RANK[worst] else "ok", "items": rows, "problems": sum(1 for r in rows if _RANK[r["state"]])}

    def _vms(self) -> list[dict]:
        def ask():
            try:
                return self.vm.list()
            except VmError as e:
                self.log.info("майстер: %s", e)
                return []
        return self._cached("vms", 10, ask)

    def _vm(self) -> dict:
        extra = {"vms": self._vms(), "job": self.vm.job and {"state": self.vm.job["state"], "pct": self.vm.job["pct"], "detail": self.vm.job["text"]}, "found": self.vm.folder is not None}
        chosen = self.facade.config.get("ha.vm")
        mine = next((m for m in extra["vms"] if m["path"] == chosen), None)
        if mine:
            return {"state": "done" if mine["running"] else "error", "detail": mine["name"] + (" працює" if mine["running"] else " вимкнена"), "chosen": chosen, **extra}
        if chosen:
            return {"state": "error", "detail": "Обраної машини у VMware вже немає", **extra}
        if not extra["found"]:
            return {"state": "na", "detail": "VMware на цьому комп'ютері немає", **extra}
        return {"state": "todo", "detail": "Оберіть машину з Home Assistant" if extra["vms"] else "Віртуальних машин у VMware ще немає", **extra}

    def _automation(self) -> str | None:
        """Стан автоматизації серцебиття в HA: on, off або None."""
        cid = self.facade.config.get("ha.heartbeat_automation") or beat_mod.AUTOMATION
        return self._cached("automation", 10, lambda: self._find_automation(cid))

    @staticmethod
    def _find_automation(cid: str) -> str | None:       # стани свіжі: у відкладених (до 20 с) щойно записаної ще немає
        try:
            return next((s["state"] for s in link.states(0) if s["entity_id"].startswith("automation.") and str(s["attributes"].get("id")) == cid), None)
        except Exception:                       # noqa: BLE001 — HA мовчить: про це скаже крок «Home Assistant»
            return None

    def _notify_options(self) -> list[str]:
        def ask():
            try:
                rows = link.request("GET", "/api/services", timeout=15)
                names = next((d["services"] for d in rows if d["domain"] == "notify"), {})
            except Exception:                   # noqa: BLE001
                return []
            return ["notify." + n for n in names if n not in ("persistent_notification", "send_message", "notify")]
        return self._cached("notify", 60, ask)

    def _heartbeat(self) -> dict:
        if not link.configured():
            return {"state": "wait", "detail": "Спершу під'єднайте Home Assistant", "options": []}
        st, sends = self._automation(), self.facade.beat.fresh() or self.facade.mqtt_connected()
        extra = {"options": self._notify_options()}
        if st == "on" and sends:
            return {"state": "done", "detail": "Home Assistant стежить за Mozok", **extra}
        if st == "on":
            return {"state": "error", "detail": "Автоматизація є, але сигнал до Home Assistant не доходить", **extra}
        if st is not None:
            return {"state": "error", "detail": "Автоматизацію в Home Assistant вимкнено", **extra}
        return {"state": "todo", "detail": "Ще не налаштовано", **extra}

    def _task(self) -> bool:
        def ask():
            try:
                r = self._run(["schtasks", "/query", "/tn", TASK, "/xml"], capture_output=True, text=True, errors="replace", timeout=15, creationflags=NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                return False
            return r.returncode == 0 and "mozok.exe" in r.stdout.lower() and "<enabled>false" not in r.stdout.lower().split("<triggers")[0]
        return self._cached("task", 30, ask)

    def _protect(self) -> dict:
        if not link.configured():
            return {"state": "wait", "detail": "Спершу під'єднайте Home Assistant"}
        store = getattr(self.facade, "protect", None)
        if store is None:
            return {"state": "na", "detail": ""}
        s = store.summary()
        if getattr(store, "unsigned", False):
            return {"state": "error", "detail": "Список змінено не через Mozok: перегляньте його"}
        if s["broken"]:
            return {"state": "error", "detail": "Список не читається: почніть його заново"}
        if s["reviewed"]:
            return {"state": "done", "detail": f"Захищено записів: {s['protected']}"}
        return {"state": "todo", "detail": "Ще не переглянуто"}

    def _autostart(self) -> dict:
        if not WINDOWS:                                 # на Linux ядро тримає systemd (AH-318)
            return {"state": "na", "detail": ""}
        ok = self._task()
        return {"state": "done" if ok else "todo", "detail": "Задача Windows «Mozok» працює" if ok else "Ще не налаштовано"}

    def _alerts(self) -> dict:
        d = self.facade.telegram.describe()
        return {"state": "done", "detail": d["bot"] or "Telegram під'єднано"} if d["configured"] else {"state": "todo", "detail": "Ще не під'єднано"}

    def _assistant(self) -> dict:
        if ext.helper is not None:               # дім зі своїм наглядачем помічника
            up = (self.facade.telemetry().get(ext.helper.engine) or {}).get("alive")
            return {"state": "done" if up else "error", "detail": f"{ext.helper.name} працює" if up else f"{ext.helper.name} не запущений", "missing": []}
        if self._no_agents():
            return {"state": "na", "detail": "Агентів вимкнено", "missing": []}
        claude, codex = self._login(), self._codex()      # CLI ще не відповів — це не «вийшли»
        return self.facade.assistant.step(bool(claude["signed_in"] or claude.get("silent")), bool(codex["signed_in"] or codex.get("checking")))

    def describe(self) -> dict:
        skipped, rows = self.saved.get("skipped") or [], []
        for sid, (title, why, optional) in STEPS.items():
            try:
                r = getattr(self, "_" + sid)()
            except Exception as e:               # noqa: BLE001 — один крок не ховає решту
                self.log.warning("майстер: крок %s: %r", sid, e)
                r = {"state": "error", "detail": "Не вдалося перевірити"}
            if sid in skipped and r["state"] in ("todo", "wait"):
                r["state"] = "skipped"
            rows.append({"id": sid, "title": title, "summary": why, "optional": optional, **r})
        left = [r["id"] for r in rows if r["state"] in ("todo", "error", "wait") and not (r["optional"] and r["state"] == "wait")]
        from .profile import cancelled, configured, pending
        return {"active": self.active(), "fresh": not configured(self.facade), "moving": pending(), "cancelled": cancelled(), "steps": rows, "next": left[0] if left else None, "left": len(left), "focus": self.focus,
                "chat": self._chat(), "pair": self.pair.public(),
                "tested": self.saved.get("tested"), "terminal": self.terminal, "terminal_for": self.terminal_for, "preflight": self.preflight(), "demo": self.demo.public()}

    # ---- дії ----
    def do(self, action: str, p: dict, actor: str) -> str:
        """Виконати дію. Згода вже є: натиснула людина у вікні або схвалила запит агента."""
        fn = getattr(self, "do_" + action, None)
        if fn is None or not re.fullmatch(r"[a-z_]+", action):
            raise SetupError("Такої дії немає.")
        self._memo.clear()
        try:
            text = fn(p, actor)
        except (OSError, TimeoutError) as e:             # мережа: HTTPError і URLError теж тут
            self.log.info("майстер: %s: %r", action, e)
            raise SetupError("Home Assistant не відповідає або відмовив. Перевірте крок «Home Assistant».") from None
        self._memo.clear()
        self.facade.journal.add(actor, "setup." + action, True, text)
        return text

    def _step(self, p: dict) -> str:
        if p.get("step") not in STEPS:
            raise SetupError("Такого кроку немає.")
        return p["step"]

    def do_start(self, p, actor):
        self._save(started=True, hidden=False)
        return "Майстер відкрито"

    def do_hide(self, p, actor):
        self._save(hidden=True)
        return "Майстер сховано"

    def do_skip(self, p, actor):
        sid = self._step(p)
        if sid == "agent":
            raise SetupError("Цей крок потрібен: без агента майстер не допоможе. Решту можна налаштувати й самостійно.")
        self._save(skipped=sorted({*(self.saved.get("skipped") or []), sid}))
        return f"Крок «{STEPS[sid][0]}» пропущено"

    def do_unskip(self, p, actor):
        sid = self._step(p)
        self._save(skipped=[s for s in self.saved.get("skipped") or [] if s != sid])
        return f"Крок «{STEPS[sid][0]}» повернуто"

    def do_open(self, p, actor):
        sid = self.focus = self._step(p)
        return f"Крок «{STEPS[sid][0]}» відкрито у вікні Mozok"

    def do_terminal(self, p, actor):
        what = p.get("what")
        if what not in setup_agent.TERMINALS:
            raise SetupError("Такої команди немає.")
        place = self._place()
        title, windows, linux = setup_agent.TERMINALS[what]
        command = windows if WINDOWS else linux
        if command is None:
            if place is not None:
                try:
                    place.look()                 # його могли щойно встановити
                except OSError as e:
                    raise SetupError(str(e)) from e
            command = setup_agent.login_command(what, *((_claude_exe(), codex_exe(wrapper=True)) if place is None else (place.claude(), place.codex())), WINDOWS)
            if not command:
                raise SetupError("Спершу встановіть Codex." if what == "codex_login" else "Спершу встановіть Claude Code.")
        agents = self.facade.agents
        if self.terminal:                        # попередній разовий термінал уже не потрібен
            try:
                agents.close(self.terminal)
            except AgentError:
                pass
            self.terminal = None
        self.terminal = agents.open("custom", title=title, cwd=str(pathlib.Path.home()) if place is None else place.home, command=command, once=True)["id"]
        self.terminal_for = what.split("_")[0]
        self._cli_at[self.terminal_for] = time.time()
        return f"Відкрито термінал: {title}"

    def do_host_start(self, p, actor):
        if not self.facade.agents.ensure_host():
            raise SetupError("Служба терміналів агентів не запустилась: її порт зайнятий або програму блокує антивірус.")
        return "Службу терміналів агентів запущено"

    def _show(self, target: str, done: str) -> str:
        if not self._open:
            raise SetupError("Це працює лише у Windows.")
        try:
            self._open(target)
        except OSError:
            raise SetupError("Windows не відкрила це вікно. Відкрийте його самі.") from None
        return done

    def do_open_storage(self, p, actor):
        return self._show(STORAGE_PAGE, "Відкрито «Сховище» в налаштуваннях Windows")

    def do_open_protection(self, p, actor):
        return self._show(PROTECTION_PAGE, "Відкрито «Безпека Windows»")

    # ---- демо без Home Assistant (AH-299) ----
    def do_demo(self, p, actor):
        if not self.demo.available():
            raise SetupError("Демо можна запустити лише з вікна Mozok на Windows.")
        self.demo.start(str(p.get("lang") or ""))
        return "Демо запускається й відкриється у браузері"

    def do_demo_open(self, p, actor):
        if not self.demo.show():
            raise SetupError("Демо не відкрилось: воно вже завершилось або Windows не відкрила браузер.")
        return "Демо відкрито у браузері"

    def do_demo_stop(self, p, actor):
        self.demo.stop()
        return "Демо завершено"

    def do_terminal_close(self, p, actor):
        tid, self.terminal = self.terminal, None
        if tid:
            try:
                self.facade.agents.close(tid)
            except AgentError:
                pass
        return "Термінал закрито"

    def do_chat(self, p, actor):
        """Розмова з агентом про налаштування: одна, її ж і продовжуємо. provider — кого обрала людина, коли готові обидва."""
        who = setup_agent.choose(self._login(), self._codex(), str(p.get("provider") or ""))
        if who is None:
            raise SetupError("Спершу увійдіть у Claude Code або Codex.")
        chats = self.facade.chats
        self._save(started=True, hidden=False)
        if self._chat():
            return "Розмову продовжено"
        place = self._place()
        if place is None:
            FOLDER.mkdir(parents=True, exist_ok=True)
        c = chats.create(title="Mozok setup" if p.get("lang") == "en" else "Налаштування Mozok", cwd=str(FOLDER) if place is None else place.work, **({"provider": who} if who != "claude" else {}))
        self._save(chat=c.meta["id"])
        return "Розмову з агентом почато"

    def do_heartbeat(self, p, actor):
        notify = p.get("notify") or []
        if not isinstance(notify, list) or len(notify) > 10 or not all(isinstance(n, str) for n in notify):
            raise SetupError("Параметр notify: перелік служб notify.*")
        bad = [n for n in notify if n not in self._notify_options()]
        if bad:
            raise SetupError("Такої служби сповіщень у Home Assistant немає: " + ", ".join(bad)[:200])
        if self.facade.config.get("ha.heartbeat_automation"):
            raise SetupError("Серцебиття цього дому вже веде власна автоматизація.")
        was = bool(self.facade.config.get("ha.beat", False))
        self.facade.config.set("ha.beat", True)
        try:
            if not self.facade.beat.send("running"):
                raise SetupError("Home Assistant не прийняв сигнал. Перевірте, що Mozok увійшов як адміністратор.")
            cid = beat_mod.AUTOMATION
            old = ha_tools._config("automation", cid)
            cfg = beat_mod.automation(notify, "en" if p.get("lang") == "en" else "uk")
            if {k: v for k, v in (old or {}).items() if k != "id"} != cfg:
                ha_tools.mcp_execute(self.facade, "ha_config_save", {"kind": "automation", "id": cid, "config": cfg, "base": ha_tools._hash(old)}, actor)
        except Exception:
            self.facade.config.set("ha.beat", was)
            raise
        return "Home Assistant тепер стежить за Mozok"

    def do_autostart(self, p, actor):
        if not WINDOWS:
            raise SetupError("Це працює лише у Windows.")
        exe = _exe()
        if not exe.is_file():
            raise SetupError("Встановлений Mozok не знайдено: запуск разом із Windows налаштовується лише для нього.")
        if self._task():
            return "Запуск разом із Windows уже налаштовано"
        user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"
        xml = paths.STATE / "mozok_task.xml"
        xml.write_text(task_xml(str(exe), user), encoding="utf-16")
        try:
            r = self._run(["schtasks", "/create", "/tn", TASK, "/xml", str(xml), "/f"], capture_output=True, text=True, errors="replace", timeout=30, creationflags=NO_WINDOW)
        finally:
            xml.unlink(missing_ok=True)
        if r.returncode:
            raise SetupError("Windows не дозволила створити задачу. Увімкніть «Запускати разом із Windows» у налаштуваннях.")
        return "Mozok запускатиметься разом із Windows і повертатиметься після збою"

    def do_vm_pick(self, p, actor):
        m = self.vm.find(str(p.get("vm") or ""))
        self.facade.config.set("ha.vm", m["path"])
        return f"Home Assistant працює в машині «{m['name']}»"

    def do_vm_start(self, p, actor):
        return self.vm.start(str(p.get("vm") or ""))

    def do_vm_restart(self, p, actor):
        return self.vm.restart(str(p.get("vm") or ""))

    def do_vm_console(self, p, actor):
        return self.vm.console(str(p.get("vm") or ""))

    def do_vm_create(self, p, actor):
        plan = self.vm.plan_create(str(p.get("folder") or ""))

        def done(ok, text):
            self._memo.clear()
            if ok:
                self.facade.config.set("ha.vm", str(pathlib.Path(plan["folder"]) / "home-assistant.vmx"))
            self.facade.journal.add(actor, "setup.vm_create", ok, text)
        self.vm.create(plan, done)
        return f"Створюю віртуальну машину в {plan['folder']}"

    def do_assistant_plugin(self, p, actor):
        self.facade.assistant.install_plugin()
        return "Плагін Telegram для Claude Code встановлено"

    def do_test(self, p, actor):
        text = "Mozok is set up. This is a test notification." if p.get("lang") == "en" else "Mozok налаштовано. Це пробне сповіщення."
        if self.facade.telegram.describe()["configured"]:
            self.facade.telegram.send(text)
        else:
            link.request("POST", "/api/services/persistent_notification/create", {"title": "Mozok", "message": text, "notification_id": "mozok_test"})
        self._save(tested=round(time.time()))
        return "Пробне сповіщення надіслано"

    # ---- Telegram: лише з вікна, бо тут токен ----
    def telegram(self, body: dict, actor: str) -> dict:
        if body.get("cancel"):
            self.pair.cancel()
            self.facade.run_engine_now("assistant")      # бот знову його
        elif body.get("rename"):
            name = self.facade.assistant.rename(body.get("name"))
            self.facade.journal.add(actor, "setup.assistant", True, f"Помічника перейменовано на «{name}»")
        elif body.get("to_chat"):
            self.facade.assistant.to_chat()
            self.facade.run_engine_now("assistant")
            self.facade.journal.add(actor, "setup.assistant", True, "Помічника в Telegram тепер веде розмова Mozok")
        elif isinstance(body.get("token"), str):
            if body.get("purpose") == "assistant" and self._no_agents():
                raise SetupError("Агентів вимкнено")
            if body.get("purpose") == "assistant" and self.facade.assistant is not None:
                self.facade.assistant.refuse(body["token"])
            a = self.facade.assistant
            shared = a is not None and same_bot(body["token"], a.token())
            if shared:                           # код має прочитати майстер, а не помічник
                a.talk.stop()
            self.pair.begin(body["token"], private=body.get("purpose") == "assistant")
            if shared:                           # доки починали, його міг підняти наглядач
                a.talk.stop()
        elif body.get("save"):
            name = body.get("name")
            pub = self.pair.public() or {}
            if pub.get("private"):
                from .assistant import clean_name
                clean_name(name)                 # хибне ім'я не має з'їсти вже отриманий код
                self._assistant()                # хто з агентів увійшов саме зараз: від цього залежить, хто вестиме помічника
                c = self.pair.take()
                self.facade.assistant.save(name, c["token"], c["chat"]["id"], c["offset"])
                self.facade.run_engine_now("assistant")
                self.facade.journal.add(actor, "setup.assistant", True, f"Помічника «{name}» під'єднано до бота {c['bot']}")
            else:
                c = self.pair.take()
                self.facade.telegram.save(token=c["token"], chat_id=c["chat"]["id"], route="direct")
                self.facade.journal.add(actor, "setup.alerts", True, f"Сповіщення йдуть у «{c['chat']['title']}» через {c['bot']}")
        else:
            self.pair.poll()
        return self.describe()


# ---- інструменти агента ----
_DO = {"heartbeat": "Налаштувати серцебиття в Home Assistant", "autostart": "Запускати Mozok разом із Windows", "vm_pick": "Запам'ятати віртуальну машину Home Assistant",
       "vm_start": "Запустити віртуальну машину", "vm_restart": "Перезапустити віртуальну машину", "vm_console": "Відкрити консоль віртуальної машини",
       "vm_create": "Створити віртуальну машину з Home Assistant OS", "assistant_plugin": "Встановити плагін Telegram для Claude Code",
       "test": "Надіслати пробне сповіщення", "skip": "Пропустити крок майстра"}
MCP_TOOLS: dict[str, dict] = {
    "setup_status": {"read": True, "description": "Майстер налаштування Mozok: кроки, їхній справжній стан (перевіряє ядро) і що лишилось. find=true — ще й пошукати Home Assistant у мережі.",
                     "params": {"find": "boolean?"}},
    "setup_vm": {"read": True, "description": "Віртуальні машини VMware на цьому комп'ютері: стан, пам'ять, мережа; з параметром vm — ще й кінець журналу vmware.log.",
                 "params": {"vm": "string?"}},
    "setup_open": {"read": True, "description": "Показати людині крок майстра у вікні Mozok (step: " + ", ".join(STEPS) + "). Токени вона вводить лише там.",
                   "params": {"step": "string"}},
    "setup_do": {"description": "Дія майстра (потрібна згода людини). action: " + ", ".join(_DO) + ". params: heartbeat — {notify: [служби notify.*]}; "
                                "vm_* — {vm: назва}; vm_create — {folder: порожня тека}; skip — {step}. Решта без параметрів.",
                 "params": {"action": "string", "params": "object?"}},
}


def _guard(fn, *a):
    try:
        return fn(*a)
    except ERRORS as e:
        raise SetupError(str(e)) from None


def mcp_read(facade, tool: str, args: dict):
    ob: Onboarding = facade.setup
    if tool == "setup_status":
        out = ob.describe()
        out.pop("pair", None)                    # код для бота — справа людини
        if args.get("find"):
            from .home import find
            out["found_in_network"] = find()
        return out
    if tool == "setup_vm":
        return _guard(ob.vm.log, args["vm"]) if args.get("vm") else {"vmware": ob.vm.folder is not None, "machines": _guard(ob.vm.list)}
    return {"result": _guard(ob.do_open, {"step": args.get("step")}, "agent")}


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    ob: Onboarding = facade.setup
    action, p = args.get("action"), args.get("params") or {}
    if action not in _DO:
        raise SetupError("action: " + ", ".join(_DO))
    if not isinstance(p, dict):
        raise SetupError("params: потрібен об'єкт.")
    target, note, clean = "Mozok", "", {}
    if action.startswith("vm_") and action != "vm_create":
        m = _guard(ob.vm.find, str(p.get("vm") or ""))
        clean, target, note = {"vm": m["path"]}, m["name"], m["path"]
        if action == "vm_restart":
            note += "\nHome Assistant не працюватиме кілька хвилин."
    elif action == "vm_create":
        plan = _guard(ob.vm.plan_create, str(p.get("folder") or ""))
        clean, target = {"folder": plan["folder"]}, plan["folder"]
        note = f"Завантажить близько 550 МБ із сайту Home Assistant, створить машину ({plan['cpus']} ядра, {plan['memory_mb'] >> 10} ГБ пам'яті, диск до 32 ГБ) і запустить її."
    elif action == "heartbeat":
        n = p.get("notify") or []
        if not isinstance(n, list) or any(x not in ob._notify_options() for x in n):
            raise SetupError("notify: служби з options кроку heartbeat.")
        clean, target = {"notify": n}, "Home Assistant"
        note = "Створить автоматизацію «Mozok: серцебиття». Попередження: у Home Assistant" + "".join(", " + x for x in n) + "."
    elif action == "skip":
        clean = {"step": _guard(ob._step, p)}
        target = STEPS[clean["step"]][0]
    elif action == "assistant_plugin":
        target, note = "Claude Code", "Офіційний плагін Anthropic. Для інших сесій він лишиться вимкненим."
    return {"action": action, "params": clean}, "confirm", _DO[action], target, note


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    return _guard(facade.setup.do, args["action"], args["params"], actor)
