"""Передстартова перевірка майстра (AH-216): те, без чого його кроки впираються в незрозумілу помилку."""
from __future__ import annotations
import json
import os
import subprocess
import time

from . import paths, setup_agent, setup_linux
from .home import link
from .os_process import NO_WINDOW

WINDOWS = os.name == "nt"
PREFLIGHT = {"machine": "Комп'ютер", "sandbox": "Пісочниця агентів", "agent": "Агент", "ports": "Порти Mozok", "home": "Зв'язок із Home Assistant", "disk": "Місце на диску", "antivirus": "Антивірус"}
DISK_BAD, DISK_WARN = 1 << 30, 5 << 30          # вільного місця на диску з даними, байт
_RANK = {"ok": 0, "info": 0, "warn": 1, "bad": 2}
_AV_SCRIPT = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "$p=@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | ForEach-Object { $_.displayName });"
              "$r=$null; try { $r=[bool](Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch {};"
              "@{products=$p; realtime=$r} | ConvertTo-Json -Compress")


class Preflight:
    """Частина Onboarding: комп'ютер, агент, порти, зв'язок, диск, антивірус."""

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
