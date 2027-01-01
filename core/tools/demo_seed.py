"""Початкові дані демо-режиму (AH-271): те, що в справжній установці накопичується з часом.

Копії налаштовуються й запускаються справжніми запитами до демо-ядра, тож сторінки показують те, що ядро
справді зробило — у власній одноразовій теці. Вигадана лише доба історії для «Огляду» (стан дому й навантаження
комп'ютера): без неї графіки нового ядра порожні.
"""
from __future__ import annotations
import json
import math
import pathlib
import re
import time
import urllib.error
import urllib.request

FILES = {
    "automations.yaml": "- alias: Evening lights\n  trigger:\n    - platform: sun\n      event: sunset\n  action:\n    - service: light.turn_on\n      target:\n        area_id: living\n",
    "configuration.yaml": "default_config:\nautomation: !include automations.yaml\n",
    "notes/boiler.md": "# Boiler\n\nService every autumn. Pressure 1.5 bar.\n",
    "notes/network.md": "# Network\n\nRouter in the hallway cabinet. Guest Wi-Fi is on a separate network.\n",
    "dashboards/main.yaml": "title: Home\nviews:\n  - title: Overview\n    cards: []\n",
}

MEMORY = {      # що «запам'ятав» вигаданий агент (AH-231)
    "uk": [
        ("quiet-hours", "feedback", "Тихі години", "після 22:00 без голосових оголошень у спальнях", "Після 22:00 не вмикати голосові оголошення у спальнях.\n\n**Чому:** діти сплять.\n**Як діяти:** термінове — лише пуш на телефон."),
        ("boiler-pressure", "project", "Котел", "робочий тиск 1,5 бар, обслуговування восени", "Робочий тиск холодної системи — 1,5 бар. Нижче 1,0 — підкачати й перевірити вузол у котельні.\n\nОбслуговування щоосені."),
        ("ask-before-restart", "feedback", "Перезапуск — із дозволу", "Home Assistant не перезапускати вдень без запитання", "Удень Home Assistant працює на всю родину: спершу запитати, а краще відкласти на ніч."),
        ("router-place", "reference", "Де роутер", "шафа в коридорі, гостьова мережа окремо", "Роутер у шафі в коридорі. Гостьова мережа відділена від пристроїв дому."),
    ],
    "en": [
        ("quiet-hours", "feedback", "Quiet hours", "no voice announcements in the bedrooms after 22:00", "No voice announcements in the bedrooms after 22:00.\n\n**Why:** the children are asleep.\n**What to do:** urgent things go to the phone only."),
        ("boiler-pressure", "project", "Boiler", "working pressure 1.5 bar, serviced in autumn", "Working pressure of the cold system is 1.5 bar. Below 1.0, top it up and check the valves in the boiler room.\n\nServiced every autumn."),
        ("ask-before-restart", "feedback", "Ask before a restart", "do not restart Home Assistant in the daytime without asking", "In the daytime the whole family relies on Home Assistant: ask first, or better leave it for the night."),
        ("router-place", "reference", "Where the router is", "hallway cabinet, guest network kept apart", "The router is in the hallway cabinet. The guest network is separate from the home devices."),
    ],
}


def seed(data: pathlib.Path, lang: str = "uk") -> None:
    """До запуску ядра: вигадані файли «дому», які буде що копіювати."""
    for rel, text in FILES.items():
        p = data / "demo-home-files" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    memory = data / "no-claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(data / "demo-home-files")) / "memory"
    memory.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, kind, title, about, body in MEMORY.get(lang, MEMORY["uk"]):
        (memory / f"{name}.md").write_text(f"---\nname: {name}\ndescription: {json.dumps(about, ensure_ascii=False)}\nmetadata:\n  type: {kind}\n---\n\n{body}\n", encoding="utf-8")
        rows.append(f"- [{title}]({name}.md) — {about}\n")
    (memory / "MEMORY.md").write_text("# Memory index\n\n" + "".join(rows), encoding="utf-8")
    (data / "demo-copies").mkdir(exist_ok=True)
    now = time.time()
    state = data / "state"
    state.mkdir(exist_ok=True)
    # Доба стану: спокійно, удень дві години з однією проблемою, далі знову спокійно.
    health = [[round(now - 86400 + k * 540), "warn" if 100 <= k < 113 else "ok", 1 if 100 <= k < 113 else 0] for k in range(160)]
    (state / "health_history.json").write_text(json.dumps(health), encoding="utf-8")
    machine = [[now - 86400 + k * 300, {"cpu": round(9 + 6 * math.sin(k / 9) + (14 if 150 < k < 162 else 0), 1), "mem": round(58 + 5 * math.sin(k / 40), 1)}] for k in range(1, 287)]
    (state / "machine_history.json").write_text(json.dumps(machine), encoding="utf-8")


def _call(port: int, token: str, method: str, path: str, body=None, timeout: float = 60):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=None if body is None else json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as f:
            return json.loads(f.read() or b"null")
    except urllib.error.HTTPError as e:
        return {"error": e.code, "text": e.read().decode("utf-8", "replace")[:300]}


def warm(port: int, token: str, data: pathlib.Path, lang: str = "uk") -> list[str]:
    """Після запуску: дві копії (дзеркало й архів) налаштовано й зроблено, вартовий пройшов. Повертає, що не вдалося."""
    t = (lambda uk, en: en) if lang == "en" else (lambda uk, en: uk)
    bad = []
    src = str(data / "demo-home-files")
    for title, kind, sub, at in [(t("Конфігурація дому — дзеркало", "Home configuration — mirror"), "mirror", "mirror", "03:00"),
                                 (t("Конфігурація дому — архіви", "Home configuration — archives"), "archive", "archives", "03:30")]:
        res = _call(port, token, "POST", "/api/v1/backups", {"save": {"title": title, "type": kind, "sources": [src], "dest": {"kind": "path", "path": str(data / "demo-copies" / sub)},
                                                                      "schedule": {"daily": at}}, "confirmed": True})
        if not isinstance(res, dict) or res.get("error"):
            bad.append(f"save {kind}: {res}")
    state = _call(port, token, "GET", "/api/v1/backups")
    for target in (state or {}).get("targets", []):
        res = _call(port, token, "POST", f"/api/v1/jobs/{target['job']}", {"run": True, "confirmed": True})
        if not isinstance(res, dict) or res.get("error"):
            bad.append(f"run {target['job']}: {res}")
    end = time.time() + 60
    while time.time() < end:
        jobs = (_call(port, token, "GET", "/api/v1/jobs") or {}).get("jobs", [])
        if jobs and not any(j.get("running") for j in jobs):
            break
        time.sleep(1)
    _call(port, token, "POST", "/api/v1/actions/watchdog.run_now/run", {"confirmed": True})
    return bad


def chats(port: int, token: str, data: pathlib.Path, lang: str = "uk", waiting: bool = True) -> list[str]:
    """Розмови з вигаданим агентом (AH-284): одна завершена, одна чекає дозволу, одна — відповіді (waiting=False — лише завершена). Повертає, що не вдалося."""
    t = (lambda uk, en: en) if lang == "en" else (lambda uk, en: uk)
    bad = []
    now = time.time()
    limits = {"five_hour": {"used": 38, "resets_at": now + 2.4 * 3600}, "seven_day": {"used": 17, "resets_at": now + 3 * 86400}}
    status = data / "state" / "agent_status"
    status.mkdir(parents=True, exist_ok=True)
    (status / "_limits.json").write_text(json.dumps({"limits": limits, "updated": now}), encoding="utf-8")
    for title, says in [(t("Вечірнє світло", "Evening lights"), t("Зроби, щоб автоматизація вечірнього світла вмикалась трохи раніше", "Make the evening lights automation start a little earlier")),
                        (t("Опалення вночі", "Night heating"), t("Налаштуй опалення на ніч", "Set up the heating for the night")),
                        (t("Тиск у котлі", "Boiler pressure"), t("Чому котел показує низький тиск?", "Why does the boiler show low pressure?"))][0 if waiting else 2:]:
        got = _call(port, token, "POST", "/api/v1/chats", {"title": title})
        cid = got.get("opened") if isinstance(got, dict) else None
        res = _call(port, token, "POST", f"/api/v1/chats/{cid}", {"send": says}) if cid else got
        if not isinstance(res, dict) or res.get("error"):
            bad.append(f"chat {title}: {res}")
    return bad
