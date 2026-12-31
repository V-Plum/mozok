"""Збирач стану сесії Claude Code для Mozok (AH-166). Самостійний скрипт, без імпортів ядра.

Claude Code сам викликає його — як команду рядка стану й як хук (обидва задаються файлом
`--settings`, що його ядро створює для кожної сесії):

    python agent_status.py status <ключ>     # рядок стану: модель, зусилля, контекст, ліміти підписки
    python agent_status.py hook <ключ>       # хуки: хід, режим дозволів, субагенти, фонові завдання

На вході — JSON від CLI, на виході — файл state/agents/<ключ>.json (ключ = id вкладки або
«jarvis») і спільний state/agents/_limits.json. Токена підписки скрипт не бачить і сам нікуди
не ходить: ліміти приходять у JSON рядка стану. У режимі hook на stdout не пишеться нічого —
вивід хуків SessionStart/UserPromptSubmit потрапив би в контекст моделі.
"""
from __future__ import annotations
import json
import os
import pathlib
import sys
import time

# Без імпорту paths.py: скрипт запускає CLI на кожну подію, він має лишатись самостійним і швидким.
DIR = pathlib.Path(os.environ.get("MOZOK_DATA")
                   or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "MozokData")) / "state" / "agents"
# Перерваний людиною хід і помилку API CLI не вважає за Stop: без цих подій сесія «працювала» б і далі.
INTERRUPT, INTERRUPT_FROM = "Interrupt", (2, 1, 335)      # старіший CLI про невідому подію каже окремим вікном на старті
EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure", "SubagentStart", "SubagentStop", "Notification")


class _Lock:
    """Рядок стану й хуки можуть прийти одночасно — файл правимо по черзі."""

    def __init__(self, path: pathlib.Path):
        self.path, self.held = path, False

    def __enter__(self):
        for _ in range(40):
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                self.held = True
                break
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 5:      # власник замка вмер
                        self.path.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(0.025)
            except OSError:
                break
        return self

    def __exit__(self, *_):
        if self.held:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass


def _load(path: pathlib.Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: pathlib.Path, data: dict) -> None:
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for _ in range(5):                      # Windows: файл саме читає ядро — повторити
        try:
            tmp.replace(path)
            return
        except OSError:
            time.sleep(0.02)
    tmp.unlink(missing_ok=True)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def apply_status(st: dict, d: dict, now: float) -> str:
    """Оновити стан із JSON рядка стану. Повертає текст самого рядка."""
    model = d.get("model") or {}
    ctx = d.get("context_window") or {}
    cost = d.get("cost") or {}
    st["session"] = d.get("session_id")
    st["name"] = d.get("session_name")
    st["version"] = d.get("version")
    st["model"] = {"id": model.get("id"), "name": model.get("display_name") or model.get("id")}
    st["effort"] = (d.get("effort") or {}).get("level")
    st["fast"] = bool(d.get("fast_mode"))
    st["context"] = {"pct": _num(ctx.get("used_percentage")), "size": _num(ctx.get("context_window_size")),
                     "tokens": _num(ctx.get("total_input_tokens"))}
    st["cost"] = {"usd": _num(cost.get("total_cost_usd")), "api_ms": _num(cost.get("total_api_duration_ms")),
                  "added": _num(cost.get("total_lines_added")), "removed": _num(cost.get("total_lines_removed"))}
    # Запит дозволу знято, щойно сесія пішла далі: рядок стану оновлюється на кожну зміну розмови.
    att = st.get("attention")
    if att and now - (att.get("at") or 0) > 3:
        st["attention"] = None
    st["updated"] = now
    bits = [st["model"]["name"], st["effort"]]
    if st["context"]["pct"] is not None:
        bits.append(f"{st['context']['pct']:.0f}%")
    return " · ".join(str(b) for b in bits if b)


def limits_of(d: dict) -> dict:
    """Ліміти підписки з JSON рядка стану: {вікно: {used, resets_at}}. Невідомі вікна теж беремо."""
    out = {}
    for name, v in (d.get("rate_limits") or {}).items():
        if isinstance(v, dict) and _num(v.get("used_percentage")) is not None:
            out[str(name)] = {"used": v["used_percentage"], "resets_at": _num(v.get("resets_at"))}
    return out


def apply_hook(st: dict, d: dict, now: float) -> None:
    ev = d.get("hook_event_name")
    if d.get("permission_mode"):
        st["mode"] = d["permission_mode"]
    subs = st.get("subagents") if isinstance(st.get("subagents"), dict) else {}
    if ev == "SessionStart":
        st.update(working=False, since=None, attention=None, tasks=[], started=now, turns=0)
        subs = {}
        if d.get("source") in (None, "startup", "resume"):      # новий процес: режим дозволів ще невідомий
            st["mode"] = None
    elif ev == "UserPromptSubmit":
        st.update(working=True, since=now, attention=None, turns=int(st.get("turns") or 0) + 1)
    elif ev in ("Stop", "StopFailure", INTERRUPT):
        st.update(working=False, since=now, attention=None)
    elif ev == "SubagentStart" and d.get("agent_id"):
        subs[str(d["agent_id"])] = {"type": d.get("agent_type") or "", "started": now}
    elif ev == "SubagentStop":
        subs.pop(str(d.get("agent_id")), None)
    elif ev == "Notification":
        st["attention"] = {"text": str(d.get("message") or "")[:200],
                           "type": d.get("notification_type") or "", "at": now}
    if isinstance(d.get("background_tasks"), list):
        # Субагентів ведемо за подіями старт/стоп; звідси беремо решту фонових завдань (команди тощо).
        st["tasks"] = [{"id": str(t.get("id")), "type": str(t.get("type") or "")}
                       for t in d["background_tasks"] if isinstance(t, dict) and t.get("type") != "subagent"]
        if ev == "Stop":                     # субагент, якого вже немає серед фонових, — завершився
            alive = {str(t.get("id")) for t in d["background_tasks"] if isinstance(t, dict)}
            subs = {k: v for k, v in subs.items() if k in alive}
            for t in d["background_tasks"]:      # старт пропущено чи номер там інший: однаково працює і може питати дозволу
                if isinstance(t, dict) and t.get("type") == "subagent":
                    subs.setdefault(str(t.get("id")), {"type": "", "started": now})
    st["subagents"] = subs
    st["event"] = ev
    st["updated"] = now


def voice_reply(key: str, d: dict, now: float) -> None:
    """Голосове звернення (AH-196) чекає відповіді цієї сесії: хід завершено — лишити останній текст агента.

    Поза зверненням файла-позначки немає, і відповіді агента нікуди не пишуться.
    """
    ev = d.get("hook_event_name")
    if ev not in ("Stop", "StopFailure", INTERRUPT):
        return
    path = DIR / f"{key}.voice.json"
    w = _load(path)
    if w.get("id") and "reply" not in w and now >= (_num(w.get("at")) or now):
        _save(path, {**w, "reply": str(d.get("last_assistant_message") or "")[:8000] if ev == "Stop" else "", **({"broken": ev} if ev != "Stop" else {})})


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("status", "hook") or not argv[2].replace("_", "").isalnum():
        return 2
    mode, key = argv[1], argv[2]
    try:
        d = json.loads(sys.stdin.buffer.read() or b"{}")
    except ValueError:
        return 0
    if not isinstance(d, dict):
        return 0
    now = time.time()
    DIR.mkdir(parents=True, exist_ok=True)
    path = DIR / f"{key}.json"
    line = ""
    with _Lock(DIR / f"{key}.lock"):
        st = _load(path)
        if mode == "status":
            line = apply_status(st, d, now)
        else:
            apply_hook(st, d, now)
            voice_reply(key, d, now)
        _save(path, st)
    if mode == "status":
        lim = limits_of(d)
        if lim:
            _save(DIR / "_limits.json", {"limits": lim, "updated": now, "source": key})
        sys.stdout.buffer.write(line.encode("utf-8"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception:                        # збирач не має права зламати сесію агента
        sys.exit(0)
