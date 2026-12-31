"""Що робили агенти — для людей (AH-238): «Учора змінив автоматизації: 3, перезапуски: 1, відмови: 2» за день і за тиждень.

Окремого журналу не ведемо. Джерела — ті, що вже є:
  • журнал дій: усе, що агент зробив через Mozok (хто — «mcp:…»), і відмови власника;
  • події розмов Mozok: правки файлів, команди й відмови в самій розмові. Закрили розмову — її подій більше немає, і про
    це сторінка каже.
Читання (файли, стани, пошук) — не дія, його тут немає.
"""
from __future__ import annotations
import re
import time

from . import chat_text

DAYS, PER_GROUP = 7, 40
ORDER = ("denied", "restarts", "updates", "automations", "devices", "network", "backups", "pauses", "jobs", "files", "commands", "mcp", "other")
_KIND = (("ha.config.", "automations"), ("ha.call", "devices"), ("ops.restart", "restarts"), ("services.", "restarts"), ("ops.update", "updates"), ("updates.verdict", None),
         ("net.device_restart", "restarts"), ("net.", "network"), ("network.", "network"), ("backups.", "backups"), ("jobs.pause", "pauses"), ("checks.pause", "pauses"),
         ("notifications.mute", "pauses"), ("jobs.", "jobs"), ("mcp.request", None), ("agents.send", None))
EDITS, SHELLS = ("Edit", "Write", "MultiEdit", "NotebookEdit"), ("Bash", "PowerShell")
_WHO = re.compile(r"^mcp:(.*?)(?: \((?:дозволив .*|тимчасовий дозвіл|сталий дозвіл)\))?$")


def _kind(action: str):
    for start, kind in _KIND:
        if action.startswith(start):
            return kind
    return "denied" if action.startswith("mcp.") else "other"


def _from_journal(rows: list[dict], since: float) -> list[dict]:
    """rows — від найстарішого. Дія, що тривала (оновлення, перезапуск), — один запис із її підсумком, а не «Розпочато»."""
    out, open_ = [], []
    for r in rows:
        ts, action, actor, text = r.get("ts") or 0, str(r.get("action") or ""), str(r.get("actor") or ""), str(r.get("result") or "")
        if ts < since:
            continue
        if actor == "ядро" and action.startswith("ops."):
            for it in reversed(open_):
                if it["action"] == action and text.startswith(it["name"] + ":"):
                    it.update(ok=r.get("ok"), result=text)
                    open_.remove(it)
                    break
            continue
        if action == "mcp.deny":
            m = re.match(r"^Відхилено запит mcp:(.*?): (.*)$", text, re.S)
            out.append({"t": ts, "kind": "denied", "ok": False, "who": m.group(1) if m else "", "result": m.group(2) if m else text})
            continue
        m = _WHO.match(actor)
        kind = _kind(action) if m else None
        if not kind:
            continue
        it = {"t": ts, "kind": kind, "ok": r.get("ok"), "who": m.group(1), "result": text, "action": action}
        out.append(it)
        if action.startswith("ops.") and text.startswith("Розпочато: "):
            it["name"] = text[len("Розпочато: "):]
            open_.append(it)
    return out


def _from_chat(c, since: float) -> tuple[list[dict], list[tuple[float, float]]]:
    """(записи розмови, проміжки викликів Mozok у ній — за ними рядки журналу знаходять свою розмову)."""
    with c.lock:
        rows = list(c.events)
    who, done, denied, asks = {}, {}, {}, {}
    for e in rows:
        k = e.get("kind")
        if k == "tool_result":
            done[e.get("tool_id")] = e
        elif k == "ask" and not e.get("plan") and not e.get("question"):
            asks[e.get("req")] = e
        elif k == "answer" and e.get("allow") is False and e.get("by") != "mozok" and e.get("req") in asks:
            denied[asks[e["req"]].get("tool_id")] = e
    out, calls = [], []
    for e in rows:
        t = e.get("t") or 0
        if e.get("kind") != "tool" or t < since:
            continue
        name, inp, end = str(e.get("name") or ""), e.get("input") if isinstance(e.get("input"), dict) else {}, done.get(e.get("tool_id"))
        if name.startswith("mcp__mozok__"):
            calls.append((t - 1, (end.get("t") or t) + 2 if end else t + 30))
        no = denied.get(e.get("tool_id"))
        kind = "denied" if no else "files" if name in EDITS else "commands" if name in SHELLS else "mcp" if name.startswith("mcp__") and not name.startswith("mcp__mozok") else None
        if not kind or not (no or end):          # чекає дозволу, ще виконується чи обірвалась — ще не зроблено
            continue
        what = str(inp.get("file_path") or inp.get("notebook_path") or inp.get("description") or inp.get("command") or "")
        if kind in ("mcp", "denied") and not what:
            what = re.sub(r"^mcp__(.+?)__", r"\1 · ", name)
        out.append({"t": no["t"] if no and no.get("t") else t, "kind": kind, "ok": False if no else end.get("ok"), "who": "", "text": chat_text.mask(what[:400])[:200], "chat": c.meta["id"]})
    return out, calls


def build(journal_rows: list[dict], chats, now: float | None = None) -> dict:
    """{"days": [{"day", "groups"}], "week": groups, "chats": {id: назва}}; groups — [{kind, n, failed, items, more}]. journal_rows — від найстарішого."""
    now = now or time.time()
    lt = time.localtime(now)
    starts = [time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - k, 0, 0, 0, 0, 0, -1)) for k in range(DAYS)]      # перехід на літній час рахує сама система
    items, spans, titles = _from_journal(journal_rows, starts[-1]), {}, {}
    for c in chats:
        got, calls = _from_chat(c, starts[-1])
        items += got
        spans[c.meta["id"]] = calls
        titles[c.meta["id"]] = str(c.meta.get("title") or "")
    for it in items:
        if "chat" not in it:                    # лише коли розмова одна така: здогад між двома — гірший, ніж без посилання
            near = [cid for cid, calls in spans.items() if any(a <= it["t"] <= b for a, b in calls)]
            if len(near) == 1:
                it["chat"] = near[0]
        it.pop("action", None), it.pop("name", None)
    items.sort(key=lambda x: x["t"], reverse=True)

    def groups(rows):
        out = []
        for kind in ORDER:
            mine = [x for x in rows if x["kind"] == kind]
            if mine:
                n = len({x["text"] for x in mine}) if kind == "files" else len(mine)       # десять правок одного файла — один файл
                shown, seen = [], set()
                for x in mine:
                    key = (x["text"], x.get("chat")) if kind == "files" else id(x)
                    if key not in seen:
                        seen.add(key)
                        shown.append({k: v for k, v in x.items() if k != "kind"})
                out.append({"kind": kind, "n": n, "failed": 0 if kind == "denied" else sum(x["ok"] is False for x in mine), "items": shown[:PER_GROUP], "more": max(0, len(shown) - PER_GROUP)})
        return out
    days = []
    for k, a in enumerate(starts):
        b = starts[k - 1] if k else float("inf")
        days.append({"day": time.strftime("%Y-%m-%d", time.localtime(a + 7200)), "groups": groups([x for x in items if a <= x["t"] < b])})
    used = {x["chat"] for x in items if x.get("chat")}
    return {"days": days, "week": groups(items), "chats": {k: v for k, v in titles.items() if k in used}}
