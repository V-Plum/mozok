"""Що робили агенти — для людей (AH-238): «Учора змінив автоматизації: 3, перезапуски: 1, відмови: 2» за день і за тиждень.

Окремого журналу не ведемо. Джерела — ті, що вже є:
  • журнал дій: усе, що агент зробив через Mozok (хто — «mcp:…»), і відмови власника. Розмову й запит на дозвіл журнал
    записує сам (actions.ORIGIN); у старіших рядків їх немає, і здогадів за часом ми не робимо;
  • події розмов Mozok: правки файлів, команди й відмови в самій розмові. Закрили розмову — її подій більше немає, і про
    це сторінка каже.
Читання (файли, стани, пошук) — не дія, його тут немає.
"""
from __future__ import annotations
import re
import time

from . import chat_text
from .agent_guard import ERRAND_MARK

DAYS, PER_GROUP = 7, 40
KEEP_EVENTS = 4000            # стільки подій тримає розмова (chats.KEEP_EVENTS)
ORDER = ("denied", "restarts", "updates", "automations", "devices", "network", "backups", "pauses", "jobs", "files", "commands", "mcp", "other")
_KIND = (("ha.config.", "automations"), ("ha_config_", "automations"), ("ha.call", "devices"), ("ha_call", "devices"), ("ops.restart", "restarts"), ("restart", "restarts"), ("services.", "restarts"),
         ("ops.update", "updates"), ("update_install", "updates"), ("updates.verdict", None), ("net.device_restart", "restarts"), ("net_device_restart", "restarts"), ("net.", "network"), ("net_", "network"),
         ("network.", "network"), ("backups.", "backups"), ("jobs.pause", "pauses"), ("job_pause", "pauses"), ("checks.pause", "pauses"), ("check_set", "pauses"), ("notifications", "pauses"),
         ("jobs.", "jobs"), ("job_run", "jobs"), ("mcp.request", None))
EDITS, SHELLS = ("Edit", "Write", "MultiEdit", "NotebookEdit"), ("Bash", "PowerShell")
_WHO = re.compile(r"^mcp:(.*?)(?: \((?:дозволив .*|тимчасовий дозвіл|сталий дозвіл|на прохання власника в Telegram)\))?$")


def _kind(action: str):
    name = action.removeprefix("failed.")        # «failed.<інструмент>» — дозволена дія, що не вдалась
    for start, kind in _KIND:
        if name.startswith(start):
            return kind
    return "denied" if action.startswith("mcp.") else "other"


def _parts(text: str) -> dict:
    """«Дія — ціль» окремими полями: так кожне перекладається цілим словником, а не вгадується в рядку."""
    title, sep, target = text.partition(" — ")
    return {"title": title, "target": target} if sep else {"result": text}


def _from_journal(rows: list[dict], since: float) -> list[dict]:
    """rows — від найстарішого. Дія, що тривала (оновлення, перезапуск), — один запис із її підсумком, а не «Розпочато»."""
    out, long = [], {}
    for r in rows:
        ts, action, actor, text = r.get("ts") or 0, str(r.get("action") or ""), str(r.get("actor") or ""), str(r.get("result") or "")
        if ts < since:
            continue
        p = r.get("params") if isinstance(r.get("params"), dict) else {}
        link = {k: p[k] for k in ("chat", "approval") if isinstance(p.get(k), str)}
        if action.startswith("ops.") and text.startswith("Розпочато: "):
            long.pop((action, text[len("Розпочато: "):]), None)      # хтось почав те саме знову: дальші підсумки — вже не про давню дію агента
        if actor == "ядро" and text.startswith("Помічено: "):
            seen = text[len("Помічено: "):]
            for k in [k for k in long if k[0] == action and seen.startswith(k[1])]:
                del long[k]
            continue
        if actor == "ядро" and action.startswith("ops."):
            # підсумок, а згодом, буває, і «все повернулось»: діє останнє слово про ту саму дію
            it = next((it for (a, name), it in long.items() if a == action and text.startswith(name + ":")), None)
            if it:
                name = next(n for (a, n), x in long.items() if x is it)
                it.update(_parts(name), ok=r.get("ok"), result=text[len(name) + 1:].strip())
            continue
        if actor == "ядро" and action == "mcp.interrupted":
            m = re.match(r"^Запит mcp:(.*?): (.*?)(?:\. (Ядро .*))?$", text, re.S)
            out.append({"t": ts, "kind": "other", "ok": r.get("ok"), "who": m.group(1) if m else "", **_parts(m.group(2) if m else text), **({"result": m.group(3)} if m and m.group(3) else {}), **link})
            continue
        if action == "mcp.deny":
            m = re.match(r"^Відхилено запит mcp:(.*?): (.*)$", text, re.S)
            out.append({"t": ts, "kind": "denied", "ok": False, "who": m.group(1) if m else "", **_parts(m.group(2) if m else text), **link})
            continue
        m = _WHO.match(actor)
        kind = _kind(action) if m else None
        if not kind:
            continue
        it = {"t": ts, "kind": kind, "ok": r.get("ok"), "who": m.group(1), "result": text, **link}
        if action.startswith("failed."):
            it.update(title=str(p.get("title") or ""), target=str(p.get("target") or ""), result=str(p.get("error") or text))
        if p.get("id") and kind == "automations":
            it["same"] = f"{p.get('kind')}/{p['id']}"
        out.append(it)
        if action.startswith("ops.") and text.startswith("Розпочато: "):
            long[(action, text[len("Розпочато: "):])] = it
    return out


def _from_chat(c, since: float) -> list[dict]:
    """Правки, команди, інші сервери MCP і відмови з подій розмови. Текст — сирий: приховуємо лише те, що показуємо."""
    with c.lock:
        rows = list(c.events)
    done, denied, unanswered, asks = {}, {}, set(), {}
    for e in rows:
        k = e.get("kind")
        if k == "tool_result":
            done[e.get("tool_id")] = e
        elif k == "ask" and not e.get("plan") and not e.get("question"):
            asks[e.get("req")] = e
        elif k == "answer" and e.get("allow") is False and e.get("req") in asks:
            tid = asks[e["req"]].get("tool_id")
            if e.get("by") == "mozok":           # ніхто не відповів або хід перервано: дії не було, але й відмови теж
                unanswered.add(tid)
            else:
                denied[tid] = e
    out = []
    for e in rows:
        t, tid = e.get("t") or 0, e.get("tool_id")
        if e.get("kind") != "tool" or t < since or tid in unanswered:
            continue
        name, inp, end, no = str(e.get("name") or ""), e.get("input") if isinstance(e.get("input"), dict) else {}, done.get(tid), denied.get(tid)
        if not no and end and end.get("ok") is False and ERRAND_MARK in str(end.get("text") or ""):
            no = end                             # відмовив хук доручення: до запиту справа не дійшла
        kind = "denied" if no else "files" if name in EDITS else "commands" if name in SHELLS else "mcp" if name.startswith("mcp__") and not name.startswith("mcp__mozok") else None
        if not kind or not (no or end):          # чекає дозволу, ще виконується чи обірвалась — ще не зроблено
            continue
        it = {"t": no["t"] if no and no.get("t") else t, "kind": kind, "ok": False if no else end.get("ok"), "who": "", "chat": c.meta["id"]}
        if name in SHELLS:                       # сама команда, а не те, як її назвав агент: слова агента — лише пояснення
            it.update(text=str(inp.get("command") or ""), note=str(inp.get("description") or ""))
        else:
            it["text"] = str(inp.get("file_path") or inp.get("notebook_path") or "") or re.sub(r"^mcp__(.+?)__", r"\1 · ", name)
            if kind == "files":
                it["same"] = it["text"]
        out.append(it)
    return out


def _public(it: dict, asked: dict) -> dict:
    out = {k: v for k, v in it.items() if k not in ("kind", "same", "approval")}
    for k, n in (("text", 200), ("note", 120)):
        if out.get(k):
            out[k] = chat_text.mask(out[k][:n * 2])[:n]
    if not out.get("note"):
        out.pop("note", None)
    r = asked.get(it.get("approval"))            # запити зберігаються недовго: коли його вже немає — і показувати нічого
    if r:
        out["request"] = {"summary": chat_text.mask(str(r.get("summary") or "")[:3000])[:1500], "state": r.get("state"), "at": r.get("decided_at")}
    return out


def build(journal_rows: list[dict], chats, now: float | None = None, requests=(), journal_since: float | None = None) -> dict:
    """{"days": [{"day", "groups"}], "week": groups, "chats": {id: назва}}; groups — [{kind, n, failed, items, more}]. journal_rows — від найстарішого.
    n — скільки зроблено, failed — скільки не вдалося; для файлів і автоматизацій це різні файли й автоматизації, а не спроби.
    Команда, що завершилась помилкою, все одно виконувалась, тож вона і в n, і в failed."""
    now = now or time.time()
    lt = time.localtime(now)
    starts = [time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - k, 0, 0, 0, 0, 0, -1)) for k in range(DAYS)]      # перехід на літній час рахує сама система
    items, titles = _from_journal(journal_rows, starts[-1]), {}
    for c in chats:
        items += _from_chat(c, starts[-1])
        titles[c.meta["id"]] = str(c.meta.get("title") or "")
    # Журнал і стрічка розмови тримають останні тисячі рядків: за насичений тиждень найстаріше могло вже зникнути, і це треба сказати.
    cut = journal_since is not None and journal_since > starts[-1]
    for c in chats:
        with c.lock:
            cut = cut or (len(c.events) >= KEEP_EVENTS and (c.events[0].get("t") or 0) > starts[-1])
    items.sort(key=lambda x: x["t"], reverse=True)
    asked = {r.get("id"): r for r in requests}

    def groups(rows):
        out = []
        for kind in ORDER:
            mine = [x for x in rows if x["kind"] == kind]
            if not mine:
                continue
            key = lambda x: x.get("same") or id(x)       # noqa: E731
            good = {key(x) for x in mine if x["ok"] is not False}
            bad = {key(x) for x in mine if x["ok"] is False} - good
            shown, seen = [], set()
            for x in mine:                               # найсвіжіше про файл чи автоматизацію; невдалу спробу не показуємо, коли інша вдалась
                k = (key(x), x.get("chat")) if kind == "files" else key(x)
                if k in seen or (x.get("same") in good and x["ok"] is False):
                    continue
                seen.add(k)
                shown.append(x)
            n = len(good) + (len(bad) if kind in ("denied", "commands") else 0)
            out.append({"kind": kind, "n": n, "failed": 0 if kind == "denied" else len(bad), "items": [_public(x, asked) for x in shown[:PER_GROUP]], "more": max(0, len(shown) - PER_GROUP)})
        return out
    days = []
    for k, a in enumerate(starts):
        b = starts[k - 1] if k else float("inf")
        days.append({"day": time.strftime("%Y-%m-%d", time.localtime(a + 7200)), "groups": groups([x for x in items if a <= x["t"] < b])})
    used = {x["chat"] for x in items if x.get("chat")}
    return {"days": days, "week": groups(items), "chats": {k: v for k, v in titles.items() if k in used}, "cut": bool(cut)}
