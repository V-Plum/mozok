"""Початкові дані демо-режиму (AH-271): те, що в справжній установці накопичується з часом.

Копії налаштовуються й запускаються справжніми запитами до демо-ядра, тож сторінки показують те, що ядро
справді зробило — у власній одноразовій теці. Вигадана лише доба історії для «Огляду» (стан дому й навантаження
комп'ютера): без неї графіки нового ядра порожні.
"""
from __future__ import annotations
import json
import math
import pathlib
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


def seed(data: pathlib.Path, lang: str = "uk") -> None:
    """До запуску ядра: вигадані файли «дому», які буде що копіювати."""
    for rel, text in FILES.items():
        p = data / "demo-home-files" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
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


def chats(port: int, token: str, data: pathlib.Path, lang: str = "uk") -> list[str]:
    """Розмови з вигаданим агентом (AH-284): одна завершена, одна чекає дозволу, одна — відповіді. Повертає, що не вдалося."""
    t = (lambda uk, en: en) if lang == "en" else (lambda uk, en: uk)
    bad = []
    now = time.time()
    limits = {"five_hour": {"used": 38, "resets_at": now + 2.4 * 3600}, "seven_day": {"used": 17, "resets_at": now + 3 * 86400}}
    status = data / "state" / "agent_status"
    status.mkdir(parents=True, exist_ok=True)
    (status / "_limits.json").write_text(json.dumps({"limits": limits, "updated": now}), encoding="utf-8")
    for title, says in [(t("Вечірнє світло", "Evening lights"), t("Зроби, щоб автоматизація вечірнього світла вмикалась трохи раніше", "Make the evening lights automation start a little earlier")),
                        (t("Опалення вночі", "Night heating"), t("Налаштуй опалення на ніч", "Set up the heating for the night")),
                        (t("Тиск у котлі", "Boiler pressure"), t("Чому котел показує низький тиск?", "Why does the boiler show low pressure?"))]:
        got = _call(port, token, "POST", "/api/v1/chats", {"title": title})
        cid = got.get("opened") if isinstance(got, dict) else None
        res = _call(port, token, "POST", f"/api/v1/chats/{cid}", {"send": says}) if cid else got
        if not isinstance(res, dict) or res.get("error"):
            bad.append(f"chat {title}: {res}")
    return bad
