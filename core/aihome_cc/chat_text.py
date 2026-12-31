"""Пошук у всіх розмовах і експорт розмови в Markdown із прихованими секретами (AH-228).

Експорт — це текст, який люди пересилають і публікують, тому:
  • вивід інструментів (файли, журнали, відповіді команд) не потрапляє зовсім — лише назва й короткий опис виклику;
  • у решті тексту приховується все, що схоже на секрет, і точні значення ключів, які знає саме ядро.
Правила приховування навмисно грубі: зайве «•••» у тексті дешевше за витік. Повної гарантії вони не дають, і
вікно про це каже.
"""
from __future__ import annotations
import json
import re
import time

HIDDEN = "•••"
MAX_HITS, PER_CHAT, AROUND = 40, 4, 70
MAX_TEXT = 20_000                  # символів однієї репліки в експорті

_NAME = (r"(?:[\w.\-]*(?:pass(?:word|wd|phrase|code)|pwd|secret|token|api[_\-]?key|private[_\-]?key|access[_\-]?key|credential|authorization)[\w.\-]*"
         r"|(?:api|private|access|secret)\s+key|пароль|паролем|пароля|паролі|токен\w*|секрет\w*|ключ(?:ем|а|і)?\s+(?:api|доступу|шифрування)|(?:пін|pin)(?:[\- ]?код\w*)?|код\s+(?:доступу|замка))")
_SKIP = r"(?!•••|!secret\b|\$\{|\{\{|<|\*{3})"
_RULES = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S), HIDDEN),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]+){0,2}"), HIDDEN),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w\-]{16,}|\bxox[abeprs]-[\w\-]{10,}|\bA(?:KI|SI)A[A-Z0-9]{16}\b|\bAIza[\w\-]{30,}|\bATATT[\w\-=]{20,}"), HIDDEN),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{35}\b"), HIDDEN),                                   # бот Telegram
    (re.compile(r"(?i)\b(bearer|basic)\s+" + _SKIP + r"[A-Za-z0-9._~+/=\-]{8,}"), r"\1 " + HIDDEN),
    (re.compile(r"(\b[a-z][a-z0-9+.\-]*://)[^/@\s:]*:[^/@\s]+@", re.I), r"\1" + HIDDEN + "@"),
    (re.compile(r"(?i)([?&](?:[\w\-]*(?:token|key|secret|password|pass|sig|signature|auth|code)[\w\-]*)=)" + _SKIP + r"[^&\s\"'<>)]+"), r"\1" + HIDDEN),
    (re.compile(r"(?i)((?:^|\s)-{1,2}(?:password|pass|token|secret|api-?key|key)[ =]+)" + _SKIP + r"(\"[^\"\n]*\"|'[^'\n]*'|\S+)"), r"\1" + HIDDEN),
    (re.compile(r"(?i)((?<![\w])[\"']?" + _NAME + r"[\"'`*]*[ \t]*(?:[:=]|—|–|-(?=[ \t]))[ \t*`]*+)" + _SKIP + r"(\"(?:\\.|[^\"\\\n])*\"|'[^'\n]*'|(?:(?:bearer|basic)\s+)?[^\s\"'`,;<>]+)"), r"\1" + HIDDEN),
]
_LONG = re.compile(r"(?<![\w/+\-])[A-Za-z0-9_+=\-]{32,}(?![\w/+\-])")


def _random(m: re.Match) -> str:
    """Довгий рядок без пробілів із малими, великими літерами й цифрами — майже напевно ключ, а не слово чи хеш коміту."""
    s = m.group(0)
    return HIDDEN if re.search(r"[a-z]", s) and re.search(r"[A-Z]", s) and len(re.findall(r"\d", s)) >= 3 else s


def mask(text: str, known=()) -> str:
    """Текст без секретів. known — точні значення, які ядро знає саме."""
    text = str(text or "")
    for v in known:
        if isinstance(v, str) and len(v) >= 6:
            text = text.replace(v, HIDDEN)
    for rx, to in _RULES:
        text = rx.sub(to, text)
    return _LONG.sub(_random, text)


# ---- пошук ----
def _norm(s: str) -> str:
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in s).translate({0x2019: "'", 0x02BC: "'", 0x60: "'", 0xA0: " "})


def _said(ev: dict) -> str:
    """Слова людини й агента: повідомлення, відповіді, питання агента та план. Вивід інструментів не шукаємо."""
    kind = ev.get("kind")
    if kind in ("user", "text", "error") and not ev.get("parent"):
        return str(ev.get("text") or "")
    if kind == "ask" and ev.get("plan"):
        return str(ev.get("plan_text") or "")
    if kind == "answer" and isinstance(ev.get("answers"), dict):
        return "\n".join(f"{q} — {a}" for q, a in ev["answers"].items())
    return ""


def _cut(text: str, at: int, n: int) -> dict:
    a, b = max(0, at - AROUND), min(len(text), at + n + AROUND)
    flat = lambda s: re.sub(r"\s+", " ", re.sub(r"\*\*|`", "", s))
    return {"before": ("…" if a else "") + flat(text[a:at]).lstrip(), "match": text[at:at + n], "after": flat(text[at + n:b]).rstrip() + ("…" if b < len(text) else "")}


def search(chats, query: str) -> list[dict]:
    """[{chat, title, in_title, hits: [{seq, t, who, before, match, after}], more}] — найсвіжіші розмови першими.
    Збіг — усі слова запиту в одній репліці; показуємо місце, де є вся фраза, а коли її немає — перше зі слів."""
    whole = re.sub(r"\s+", " ", _norm(str(query or "")[:200])).strip()
    words = whole.split(" ") if whole else []
    if len(whole) < 2:
        return []
    out, total = [], 0
    for c in sorted(chats, key=lambda c: c.meta.get("last") or c.meta.get("created") or 0, reverse=True):
        with c.lock:
            rows = list(c.events)
        hits, more = [], 0
        for ev in reversed(rows):
            text = _said(ev)
            low = _norm(text)
            if not text or not all(w in low for w in words):
                continue
            if len(hits) >= PER_CHAT or total + len(hits) >= MAX_HITS:
                more += 1
                continue
            at = low.find(whole)
            n = len(whole) if at >= 0 else len(words[0])
            at = at if at >= 0 else low.find(words[0])
            hits.append({"seq": ev["seq"], "t": ev.get("t"), "who": "user" if ev["kind"] in ("user", "answer") else "agent", **_cut(text, at, n)})
        named = all(w in _norm(c.meta.get("title") or "") for w in words)
        if hits or named or more:
            total += len(hits)
            out.append({"chat": c.meta["id"], "title": c.meta.get("title") or "", "in_title": named, "hits": hits, "more": more})
    return out


# ---- експорт ----
def _quote(text: str) -> str:
    return "\n".join("> " + x if x else ">" for x in text.split("\n"))


def to_markdown(chat, known=(), lang: str = "uk", now: float | None = None) -> dict:
    """{"name", "text", "messages", "hidden"}: розмова для людини, яка її не бачила. hidden — скільки місць приховано."""
    uk = lang == "uk"
    say = lambda a, b: a if uk else b
    with chat.lock:
        rows, title = list(chat.events), str(chat.meta.get("title") or "")
    hidden = 0

    def safe(s, cap=MAX_TEXT):
        nonlocal hidden
        s = str(s or "").strip()
        was = s.count(HIDDEN)
        m = mask(s, known)
        hidden += max(0, m.count(HIDDEN) - was)
        return m if len(m) <= cap else m[:cap] + say("\n\n…(обрізано)", "\n\n…(cut)")
    when = lambda ts: time.strftime("%d.%m.%Y %H:%M", time.localtime(ts or 0))
    out, tools, messages, asked = [], 0, 0, {}

    def flush():
        nonlocal tools
        if tools:
            out.append("_" + say(f"Дій агента: {tools}", f"Agent actions: {tools}") + "_")
            tools = 0
    for e in rows:
        kind = e.get("kind")
        if e.get("parent"):
            continue
        if kind == "tool":
            tools += 1
            continue
        if kind == "ask":
            asked[e.get("req")] = str(e.get("name") or "")
        text = ""
        if kind == "user":
            files = [safe(f.get("name"), 200) for f in e.get("files") or [] if isinstance(f, dict)]
            text = f"### {say('Власник', 'Owner')} · {when(e.get('t'))}\n\n" + safe(e.get("text"))
            if files:
                text += "\n\n_" + say("Вкладення: ", "Attachments: ") + ", ".join(files) + "_"
        elif kind == "text":
            text = f"### {say('Агент', 'Agent')} · {when(e.get('t'))}\n\n" + safe(e.get("text"))
        elif kind == "ask" and e.get("plan"):
            text = f"### {say('План агента', 'The agent’s plan')} · {when(e.get('t'))}\n\n" + safe(e.get("plan_text"), 40_000)
        elif kind == "answer":
            if isinstance(e.get("answers"), dict):
                text = "\n>\n".join(_quote(f"**{safe(q, 2000)}**\n{safe(a, 2000)}") for q, a in e["answers"].items())
            else:
                name = safe(asked.get(e.get("req")), 120)
                text = _quote((say("Дозволено", "Allowed") if e.get("allow") else say("Відмовлено", "Denied")) + (f": `{name}`" if name else "") + (f" — {safe(e.get('message'), 2000)}" if e.get("message") else ""))
        elif kind == "error":
            text = _quote(say("Помилка: ", "Error: ") + safe(e.get("text"), 2000))
        if not text:
            continue
        flush()
        messages += kind in ("user", "text")
        out.append(text)
    flush()
    head = [f"# {safe(title, 200) or say('Розмова', 'Conversation')}",
            say(f"Експорт із Mozok, {when(now or time.time())}. Вивід інструментів не включено; схоже на паролі й ключі замінено на «{HIDDEN}» — перед тим як ділитися, перегляньте текст.",
                f"Exported from Mozok, {when(now or time.time())}. Tool output is left out; anything that looks like a password or a key is replaced with “{HIDDEN}” — read the text before you share it.")]
    name = re.sub(r"[^\w\- ]+", "", mask(title, known)).strip().replace(" ", "-")[:60] or "mozok"
    return {"name": name + ".md", "text": "\n\n".join(head + out) + "\n", "messages": messages, "hidden": hidden}


def known_secrets(facade=None) -> list[str]:
    """Ключі, що лежать у самого ядра: їх приховуємо за точним збігом, як би їх не було записано в тексті."""
    from . import paths, secrets as local
    out = []
    for name in ("api_token", "agent_token"):
        try:
            out.append((paths.STATE / name).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    try:
        import yaml
        data = yaml.safe_load(paths.SECRETS.read_text(encoding="utf-8")) or {}
        out += [str(v) for v in data.values() if isinstance(v, (str, int))] if isinstance(data, dict) else []
    except Exception:      # noqa: BLE001 — файлу зазвичай немає
        pass
    from . import home
    tg, net = getattr(facade, "telegram", None), getattr(facade, "network", None)
    get = [home.link.token, local.ha_token, lambda: local.telegram()[0], lambda: local.ha_user()[1]]
    get += [tg._app_token] if tg is not None else []
    get += [lambda rid=r["id"]: net._secret(rid) for r in (net._records() if net is not None else [])]
    for fn in get:
        try:
            out.append(fn())
        except Exception:  # noqa: BLE001 — сховище зайняте чи порожнє: лишаються загальні правила
            pass
    return sorted({x for x in out if isinstance(x, str) and len(x) >= 6}, key=len, reverse=True)
