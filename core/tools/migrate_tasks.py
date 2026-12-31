#!/usr/bin/env python
"""Перенесення задач Планувальника Windows під ядро Mozok (AH-177).

Без прапорців — лише показує план: яка задача Windows → яке завдання чи служба ядра і хто веде зараз.
    python tools\\migrate_tasks.py
    python tools\\migrate_tasks.py --apply  backup_ha      # або all
    python tools\\migrate_tasks.py --revert backup_ha      # або all

--apply  : вимикає задачу Windows (Disable, не видаляє) і через API ядра перемикає завдання на ядро;
           для служби спершу зупиняє процес задачі Windows.
--revert : навпаки — завдання знову веде Планувальник, задачу Windows увімкнено (службу ще й запущено).

Порядок безпечний до збою посередині: при --apply спершу вимикається задача Windows (гірше, що може
статись, — завдання не веде ніхто, і це видно на сторінці «Завдання»), при --revert спершу ядро
відпускає завдання. Двох запусків одночасно не буває.
«AIHome Control Center», «AIHome Maint on Shutdown» і вже вимкнені задачі сюди не входять.

Під оболонкою Mozok ядро приймає зміни лише з підписом власника (AH-253), тож --apply і --revert дістануть
відмову 403: перемикайте завдання на сторінці «Завдання» або запускайте скрипт, коли ядро працює без оболонки.
"""
from __future__ import annotations
import argparse
import json
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from aihome_cc import paths  # noqa: E402 — теку даних дає MOZOK_DATA

CC_DIR = paths.DATA
CORE = "http://127.0.0.1:8787"
NO_WINDOW = 0x08000000


def api(path: str, body: dict | None = None):
    token = (CC_DIR / "state" / "api_token").read_text(encoding="ascii").strip()
    req = urllib.request.Request(CORE + path, data=None if body is None else json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def schtasks(*args: str) -> tuple[int, str]:
    r = subprocess.run(["schtasks", *args], capture_output=True, creationflags=NO_WINDOW, timeout=60)
    return r.returncode, (r.stdout + r.stderr).decode("cp866", errors="replace").strip()


def task_state(name: str) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        f"(Get-ScheduledTask -TaskName '{name}' -ErrorAction SilentlyContinue).State"],
                       capture_output=True, creationflags=NO_WINDOW, timeout=60)
    return r.stdout.decode("utf-8", errors="replace").strip() or "немає"


def plan() -> list[dict]:
    """Завдання з двома подобами: з jobs.yaml (назва задачі Windows) і від ядра (хто веде зараз)."""
    import yaml
    defs = {str(d["id"]): d for d in (yaml.safe_load((CC_DIR / "jobs.yaml").read_text(encoding="utf-8")) or {}).get("jobs") or []}
    rows = []
    for j in api("/api/v1/jobs")["jobs"]:
        d = defs.get(j["id"]) or {}
        if j.get("mode") is None or not d.get("task"):
            continue
        rows.append({"id": j["id"], "title": j["title"], "task": d["task"], "mode": j["mode"],
                     "service": bool((d.get("native") or {}).get("service")), "paused": j["paused"],
                     "schedule": j.get("schedule") or "", "running": bool(j.get("running"))})
    return rows


def show(rows: list[dict]) -> None:
    if not rows:
        print("Ядро не показує завдань із двома подобами: воно ще працює зі старим кодом — перезапустіть ядро.")
    for r in rows:
        who = "ядро Mozok" if r["mode"] == "native" else "Планувальник Windows"
        kind = "служба" if r["service"] else "завдання"
        print(f"{r['id']:<24} {kind:<9} задача «{r['task']}» [{task_state(r['task'])}] · веде: {who}"
              f"{' · на паузі' if r['paused'] else ''} · {r['schedule']}")


def apply(r: dict) -> None:
    if r["mode"] == "native":
        print(f"{r['id']}: уже веде ядро — пропускаю")
        return
    if r["running"] and not r["service"]:   # служба працює завжди — її якраз і треба зупинити й перезапустити під ядром
        print(f"{r['id']}: зараз виконується — пропускаю, повторіть пізніше")
        return
    if r["service"]:
        schtasks("/end", "/tn", r["task"])                  # зупинити процес задачі, щоб не було двох копій
    code, text = schtasks("/change", "/tn", r["task"], "/disable")
    if code != 0:
        print(f"{r['id']}: задачу Windows не вимкнено ({text[:120]}) — завдання лишається за Планувальником")
        return
    res = api(f"/api/v1/jobs/{r['id']}", {"mode": "native"})
    if not res.get("ok"):
        schtasks("/change", "/tn", r["task"], "/enable")
        print(f"{r['id']}: ядро відмовило ({res.get('result') or res.get('error')}) — задачу Windows увімкнено назад")
        return
    print(f"{r['id']}: веде ядро Mozok; задачу «{r['task']}» вимкнено")


def revert(r: dict) -> None:
    if r["mode"] != "native":
        print(f"{r['id']}: уже веде Планувальник — пропускаю")
        return
    res = api(f"/api/v1/jobs/{r['id']}", {"mode": "wintask"})
    if not res.get("ok"):
        print(f"{r['id']}: ядро відмовило ({res.get('result') or res.get('error')}) — нічого не змінено")
        return
    code, text = schtasks("/change", "/tn", r["task"], "/enable")
    if code != 0:
        print(f"{r['id']}: ядро відпустило, але задачу Windows не ввімкнено ({text[:120]}) — увімкніть вручну")
        return
    if r["service"]:
        schtasks("/run", "/tn", r["task"])
    print(f"{r['id']}: веде Планувальник Windows; задачу «{r['task']}» увімкнено")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Перенесення задач Планувальника під ядро Mozok")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", metavar="ID|all")
    g.add_argument("--revert", metavar="ID|all")
    a = ap.parse_args(argv)
    try:
        rows = plan()
    except (urllib.error.URLError, OSError) as e:
        print(f"Ядро не відповідає: {e}")
        return 2
    which = a.apply or a.revert
    if not which:
        show(rows)
        return 0
    chosen = rows if which == "all" else [r for r in rows if r["id"] == which or r["task"] == which]
    if not chosen:
        print(f"Немає такого завдання: {which}. Доступні: {', '.join(r['id'] for r in rows)}")
        return 1
    for r in chosen:
        (apply if a.apply else revert)(r)
    print()
    show(plan())
    return 0


if __name__ == "__main__":
    sys.exit(main())
