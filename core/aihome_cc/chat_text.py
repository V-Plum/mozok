"""Пошук у всіх розмовах і експорт розмови в Markdown із прихованими секретами (AH-228).

Експорт — це текст, який люди пересилають і публікують, тому:
  • виклики інструментів та їхній вивід (файли, журнали, команди) не потрапляють зовсім — лише їх кількість;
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

_HUMAN = r"(?:парол(?:ь|я|ю|ем|і|ів)|фраз\w{0,3}[ -]пароль|парольн\w{1,3}[ \t]+фраз\w{0,3}|кодов\w{1,3}[ \t]+слов\w{0,3}|password|passwd|passphrase|passcode|pass|pwd|psk)"            # слово саме по собі, а не частина назви змінної
_CODE = (r"(?:(?:пін|пин|pin)(?:[\- ]?(?:код\w{0,3}|code))?|код\w{0,3}[ \t]+(?:доступу|замка|сигналізації|домофона|воріт|хвіртки|дверей|гаража|сейфа|під'їзду|від[ \t]+[\w']{3,20})"
         r"|(?:alarm|gate|door|lock|garage|safe|entry|access|security)[ \t]+code)")
_NAME = (r"(?:[\w.\-]{0,60}?(?:passw(?:or)?d|passphrase|passcode|pwd|secret|token|api[_\-]?key|private[_\-]?key|access[_\-]?key|credential|authorization)[\w.\-]{0,60}"
         r"|(?:[\w.\-]{0,60}?[_.\-])?(?:pass|pw|psk)|[\w.\-]{0,60}?[_\-]key|(?-i:[A-Za-z]{0,40}?[a-z]Key)"
         r"|(?:api|private|access|secret)[ \t]+key|" + _HUMAN + r"|токен(?!ізац)\w{0,3}|секрет(?!ар)\w{0,4}|ключ(?:ем|а|і)?[ \t]+(?:api|доступу|шифрування|від[ \t]+[\w\-]{1,20}|wpa\d?|wi-?fi|мережі)|network[ \t]+key|" + _CODE + r")")
_SKIP = r"(?!•••|!secret\b|\$\{[^}\n]{0,80}\}(?!\S)|\{\{|<[^<>\n\d]{1,60}>(?!\w)|\*{3})"
_QUOTED = r"(\\\"(?:[^\"\\\n]|\\(?!\"))*\\\"|\"(?:\\.|[^\"\\\n])*\"|'[^'\n]*'|\[[^\]\n]{0,2000}\]|(?:(?:bearer|basic|token|digest|apikey)[ \t]+)?[^\s\"'`]+)"
_SEP = r"(?::=|=>|->|→|[:=]|—|–|-(?=[ \t]))"
_KEEP = re.compile(r"(?i)(?:str|string|int|bool|none|null|true|false|optional|required|changed|yes|no|так|ні|немає|є)[\"'`*,.;:)\]}|]*$")
_COUNT = re.compile(r"(?i)(?:tokens|токени|токенів)$")
_TAIL = re.compile(r"[`*)\]},.;:!?\"']*$")


def _value(m: re.Match) -> str:
    """Ім'я + роздільник + значення: значення зникає, розділовий знак після нього лишається."""
    head, value = m.group(1), m.group(2)
    if re.search(r"[—–\-][ \t*`]*$", head) and re.fullmatch(r"це|то|не|у|в|на|з" if re.match(r"(?i)[\"'`*]*" + _HUMAN + r"(?!\w)", head) else r"[а-яіїєґ']+[.,;:]?", value):
        return m.group(0)               # «токен — це рядок»: пояснення, а не значення
    if _KEEP.match(value) or (_COUNT.search(re.split(r"[\s:=*\"'`]", head.strip())[0]) and re.fullmatch(r"[\d.,]+[kкmм]?[,.;)]*", value, re.I)):
        return m.group(0)
    return head + HIDDEN + ("" if value[:1] in "\"'\\[" else _TAIL.search(value).group(0))


_RULES = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----|\Z)", re.S), HIDDEN),
    (re.compile(r"PuTTY-User-Key-File-.*?(?:Private-MAC:[ \t]*\w+|\Z)", re.S), HIDDEN),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]+){0,2}"), HIDDEN),
    (re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_\-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w\-]{16,}|\bxox[abeprs]-[\w\-]{10,}|\bA(?:KI|SI)A[A-Z0-9]{16}\b|\bAIza[\w\-]{30,}|\bATATT[\w\-=]{20,}"
                r"|\b(?:npm|hf)_[A-Za-z0-9]{16,}|\bGOCSPX-[\w\-]{10,}|\bya29\.[\w\-.]{10,}|\btskey-[\w\-]{10,}|\bAGE-SECRET-KEY-\w+"), HIDDEN),
    (re.compile(r"(?<!\d)\d{8,10}:[A-Za-z0-9_\-]{35}(?![\w\-])"), HIDDEN),                       # бот Telegram, і в адресі /bot…/ теж
    (re.compile(r"(?i)(hooks\.slack\.com/services/|discord(?:app)?\.com/api/webhooks/|/api/webhook/)[^\s\"'<>)`•]+"), r"\1" + HIDDEN),
    (re.compile(r"(?i)\bWIFI:[^\n]{0,300}?;;"), HIDDEN),
    (re.compile(r"(?i)(?<![0-9a-f:])(?:[0-9a-f]{2}[:, ]){7,}[0-9a-f]{2}(?![0-9a-f])"), HIDDEN),        # ключ мережі парами; MAC коротший
    (re.compile(r"(?i)(\b(?:2fa|totp|otp|двофактор\w{0,8})\b[^\n]{0,40}?)\b(?:[a-z2-7]{16,64}|(?:[a-z2-7]{4} ){3,}[a-z2-7]{4})\b"), r"\1" + HIDDEN),
    # «пароль «калинка»», «пароль admin», «password is hunter»
    (re.compile(r"(?i)(?<![\w.\-/])(" + _HUMAN + r"(?:[ \t]+[\w\-'.]{1,24}){0,3}[ \t]+[«“„])(?!•••)[^»”“\n]{1,80}(?=[»”“])"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(?<![\w.\-/])(парол(?:ь|я|ю|ем)[ \t]+)(?!wi-?fi|home|nas|mqtt|api|ssh|root|ha\b)[a-z][a-z0-9]{3,40}(?![\w])"), r"\1" + HIDDEN),
    # «пароль від роутера 48213344», «пароль від вайфаю sunflower»
    (re.compile(r"(?i)(?<![\w.\-/])(" + _HUMAN + r"(?:[ \t]+[\w\-'’]{1,24}){0,3}[ \t]+)(?<![\d\-])\d(?:[ \-]?\d){3,31}(?![\w])"), r"\1" + HIDDEN),
    (re.compile(r"(?im)(?<![\w.\-/])(парол(?:ь|я|ю|ем)[ \t]+(?:(?:від|до|на|для)(?:[ \t]+(?:[а-яіїєґ'’\-]{1,24}|wi-?fi)){1,3}|вай-?фа\w{0,2}|wi-?fi|роутера|мережі|сейфа|камери)[ \t]+)(?!wi-?fi)[a-z][a-z0-9]{3,40}(?=[ \t]*(?:[,.;!?)](?:\s|$)|$)|[ \t]+(?:і|й|та|а|але|and)[ \t])"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(?<![\w.\-/])((?:password|passphrase|passcode|pass)(?:['’]s|(?:[ \t]+(?:for|of|to)(?:[ \t]+[\w\-'’]{1,24}){1,3})?[ \t]+(?:is|was))[ \t]+)(?!(?:not|the|a|an|too|now|in|on|at|for|only|set|empty|required|missing|wrong|correct|incorrect|invalid|valid|stored|hidden|never|always|also|still|kept|saved|changed)\b|•••)[^\s,;•]+"), r"\1" + HIDDEN),
    (re.compile(r"(?<![\d\-])\d{3}-\d{2}-\d{3}(?![\d\-])"), HIDDEN),                             # код HomeKit
    (re.compile(r"(?im)\b((?:proxy-)?authorization|(?:set-)?cookie)([\"'`]*[ \t]*[:=][ \t]*+[\"']?+)(?!•••)[^\n\"']+"), r"\1\2" + HIDDEN),
    (re.compile(r"(?i)\b(bearer|basic)[ \t]+" + _SKIP + r"(?=[a-z._~+/\-]*[\d=]|(?-i:[a-z]*[A-Z]+[a-z]+[A-Z]))[A-Za-z0-9._~+/=\-]{8,}"), r"\1 " + HIDDEN),
    (re.compile(r"((?<![a-z0-9+.\-])[a-z][a-z0-9+.\-]{0,30}://)[^/\s:@]{0,200}:[^/\s]{1,300}@", re.I), r"\1" + HIDDEN + "@"),
    (re.compile(r"(?i)([?&][\w\-]{0,40}?(?:token|key|secret|password|pass|sig|signature|auth|code)[\w\-]{0,40}=)" + _SKIP + r"[^&\s\"'<>)]+"), r"\1" + HIDDEN),
    (re.compile(r"(?i)((?:^|\s)-{1,2}(?:password|pass|token|secret|api-?key|key)[ =]+)" + _SKIP + r"(\"[^\"\n]*\"|'[^'\n]*'|\S+)"), r"\1" + HIDDEN),
    (re.compile(r"((?:^|\s)(?:-u[ \t]*|--user[ =])[^\s:]{1,80}:)(?!•••)\S+"), r"\1" + HIDDEN),
    (re.compile(r"(\bsshpass[ \t]+-p[ \t]*|\b(?:mysql|mysqldump|mariadb)\b[^\n]{0,80}?[ \t]-p)(?!•••)([^\s]+)"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(\bnet[ \t]+use\b[^\n]{0,120}?/user:\S+[ \t]+)(?!•••)[^\s/]\S*"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(\bnet[ \t]+use[ \t]+(?:\S+[ \t]+){1,2})(?!•••)[^\s/\\]\S*(?=[ \t]+/user)"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(\bsetx[ \t]+" + _NAME + r"[ \t]+)" + _SKIP + r"(\"[^\"\n]*\"|\S+)"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(<([\w:\-]{0,40}?(?:password|passwd|secret|token|api-?key|psk)[\w:\-]{0,40})(?:[ \t][^<>\n]{0,200})?>)(?!•••)[^<]+(?=</)"), r"\1" + HIDDEN),
    (re.compile(r"(?i)(\"(?:name|key|id)\"\s{0,8}:\s{0,8}\"" + _NAME + r"\"\s{0,8},\s{0,8}\"value\"\s{0,8}:\s{0,8})(?!\"?•••)(\"(?:\\.|[^\"\\\n])*\"|[^\s,}]+)"), r"\1" + HIDDEN),
    # таблиця «| Пароль | X |»
    (re.compile(r"(?i)(\|[ \t*`]*(?!токени|tokens)" + _NAME + r"[^|\n]{0,40}\|[ \t]*+)(?!•••|[\-:]{2,})[^|\n]*[^|\s](?=[ \t]*\|)"), r"\1" + HIDDEN),
    # значення з нового рядка: YAML «|», «пароль:» і рядок під ним, блок коду
    (re.compile(r"(?i)(?<![\w])([\"']?" + _NAME + r"(?:[ \t]+[\w\-]{1,20}){0,4}[\"'`*]*[ \t]*:[ \t*]*(?:[|>][+\-]?)?[ \t]*\r?\n(?:[ \t]*\r?\n)?(?:[ \t]*```\w*[ \t]*\r?\n)?[ \t]*(?:[\-*][ \t]+)?[`*]{0,2})(?![\"'`]?•••|[ \t`#|>])([^\n]*[^\s`])"), r"\1" + HIDDEN),
    # «пароль: кілька слів» — до кінця фрази
    (re.compile(r"(?i)(?<![\w.\-/])(" + _HUMAN + r"(?:[ \t]+(?:\([^)\n]{0,40}\)|[\w\-'.]{1,24})){0,4}[\"'`*]*[ \t]*[:=→][ \t*`]*+)" + _SKIP
                + r"(?!(?:none|null|true|false|str|string)\b)([^\s|,;•\"'`][^\n|,;•\"'`]{0,80}?)(?=[\"'`*]*(?:[,;.!?)][ \t\n]|[ \t]*\||[ \t]+(?:#|--)|[ \t]*$|[\"'`]))", re.M), r"\1" + HIDDEN),
    (re.compile(r"(?i)((?<![\w])\\?[\"']?" + _NAME + r"\\?[\"'`*]*[ \t]*" + _SEP + r"[ \t*`]*+)" + _SKIP + _QUOTED), _value),
    (re.compile(r"(?i)(?<![\w.\-/])(" + _HUMAN + r"(?:[ \t]+[\w\-'.]{1,24}){1,4}[*`]*[ \t]+[—–\-][ \t*`]+)" + _SKIP + r"([^\s|,;•]+)"), _value),
    # «код від воріт: 4821», «PIN 4821», «код замка — 4821»
    (re.compile(r"(?i)(?<!\w)(" + _CODE + r"[^\n\d•]{0,24}?)(?<!\d)\d(?:[ \-]?\d){3,7}(?!\d)"), r"\1" + HIDDEN),
]
_LONG = re.compile(r"(?<![\w+\-])[A-Za-z0-9_+=\-]{32,}(?![\w+\-])|(?<![\w+/\-.:\\])[A-Za-z0-9+/]{40,120}={0,2}(?![\w+/=\-.])")
_WORD = re.compile(r"(?i)(?<![\w])(?:" + _HUMAN + r"|токен(?!ізац)\w{0,3}|token|secret|секрет(?!ар)\w{0,4}|api[ _\-]?key|ключ(?:ем|а|і)?[ \t]+(?:api|доступу|шифрування|від[ \t]+[\w\-]{1,20}|wpa\d?|wi-?fi|мережі))(?!\w)")
_TOKENISH = re.compile(r"(?<![\w./\\:@\-])(?=[\w!@#$%^&+=~\-]{0,64}?\d)(?=[\w!@#$%^&+=~\-]{0,64}?[^\W\d_])[\w!@#$%^&+=~\-]{6,128}(?![\w/\\:]|\.\w)")


def _random(m: re.Match) -> str:
    """Довгий рядок без пробілів із малими, великими літерами й цифрами — майже напевно ключ, а не слово чи хеш коміту."""
    s = m.group(0)
    if not (re.search(r"[a-z]", s) and re.search(r"[A-Z]", s) and (len(re.findall(r"\d", s)) >= 3 or len(s) >= 40 and re.search(r"\d", s))):
        return s
    if "/" in s:                    # шлях із великими літерами й цифрами — не ключ: у ключі вони перемішані
        kind = ["a" if c.islower() else "A" if c.isupper() else "1" if c.isdigit() else "-" for c in s]
        if sum(a != b for a, b in zip(kind, kind[1:])) < 14:
            return s
    return HIDDEN


def _near(text: str) -> str:
    """Рядок, де йдеться про пароль чи токен: усе поруч, що схоже на набір літер із цифрами, — теж секрет («паролем Калина77», «X — це пароль»)."""
    spans: list[list[int]] = []
    for m in _WORD.finditer(text):
        a = max(m.start() - 100, text.rfind("\n", 0, m.start()) + 1)
        nl = text.find("\n", m.end())
        b = min(m.end() + 100, len(text) if nl < 0 else nl)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(b, spans[-1][1])
        else:
            spans.append([a, b])
    out, last = [], 0
    for a, b in spans:
        out += [text[last:a], _TOKENISH.sub(lambda m: m.group(0) if re.fullmatch(r"[a-z]+(?:_[a-z]+)+_?\d{0,2}|[a-z]+\d|[\d.]+\w{0,3}|[A-Z]{1,6}-\d{1,6}", m.group(0)) else HIDDEN, text[a:b])]
        last = b
    return "".join(out) + text[last:]


def _tables(text: str) -> str:
    """Таблиця Markdown зі стовпцем «Пароль»: ховаємо весь стовпець."""
    if "|" not in text:
        return text
    rows, cols = text.split("\n"), []
    for i, ln in enumerate(rows):
        if "|" not in ln:
            cols = []
        elif re.fullmatch(r"[ \t|:\-]*-{2,}[ \t|:\-]*", ln[:2000]) and i:
            cols = [k for k, c in enumerate(rows[i - 1].split("|")) if re.search(r"(?i)(?<!\w)(?:" + _NAME + r")(?!\w)", c[:80]) and not re.search(r"(?i)tokens|токени|токенів", c)]
        elif cols:
            cell = ln.split("|")
            rows[i] = "|".join(f" {HIDDEN} " if k in cols and c.strip() else c for k, c in enumerate(cell))
    return "\n".join(rows)


def secretive(text: str) -> bool:
    """Чи йдеться в тексті (питанні) про пароль, код чи ключ: тоді відповідь на нього ховаємо цілком."""
    return bool(_WORD.search(text) or re.search(r"(?i)(?<!\w)" + _CODE + r"(?!\w)", text))


def asks_secret(text: str) -> bool:
    """Чи просить агент назвати пароль, код чи ключ: питанням, проханням або двокрапкою в кінці. Коротка відповідь на це — секрет."""
    return secretive(text) and bool(re.search(r"(?i)\?|:\s*$|(?<!\w)(?:напиш|введ|назв|надішл|скаж|вкаж|дайте|дай |повідом|потріб|need|requir|send|enter|type|give|tell|provide|share)", text))


def mask(text: str, known=()) -> str:
    """Текст без секретів. known — точні значення, які ядро знає саме."""
    text = str(text or "")
    for v in known:
        if isinstance(v, str) and len(v) >= 6:
            text = text.replace(v, HIDDEN)
    text = _tables(text)
    for rx, to in _RULES:
        text = rx.sub(to, text)
    return _LONG.sub(_random, _near(text))


# ---- пошук ----
def _norm(s: str) -> str:
    low = s.lower()
    if len(low) != len(s):                       # рідкісні літери довшають у малому регістрі, а місце збігу рахується за довжиною
        low = "".join(c.lower() if len(c.lower()) == 1 else c for c in s)
    return low.replace("\u2019", "'").replace("\u02bc", "'").replace("`", "'").replace("\xa0", " ")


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
_HOME = re.compile(r"(?i)\b[a-z]:[\\/]{1,2}Users[\\/]{1,2}[^\\/\s\"'`<>|]+|(?<![\w.])/(?:home|Users)/[^/\s\"'`]+")      # домашня тека несе ім'я людини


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
        cut = len(s) > cap
        if cut:                                 # ріжемо до приховування й між словами: половина ключа вже не схожа на ключ
            s = s[:cap]
            s = s[:max(s.rfind("\n"), s.rfind(" "), cap - 1000)]
        was = s.count(HIDDEN)
        m = _HOME.sub("~", mask(s, known))
        hidden += max(0, m.count(HIDDEN) - was)
        if cut:
            m += ("\n```" if m.count("```") % 2 else "") + say("\n\n…(обрізано)", "\n\n…(cut)")
        return m
    when = lambda ts: time.strftime("%d.%m.%Y %H:%M", time.localtime(ts or 0))
    out, tools, messages, asked = [], 0, 0, {}
    lost = {n for e in rows if e.get("kind") == "dropped" for n in (e.get("of") if isinstance(e.get("of"), list) else [e.get("of")])}
    before = ""                                 # що агент сказав перед цим: коротка відповідь на «який пароль?» — секрет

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
            words = str(e.get("text") or "").strip()
            if words and len(words) <= 80 and len(words.split()) <= 6 and asks_secret(before[-400:]):
                words, hidden = HIDDEN, hidden + 1
            text = f"### {say('Власник', 'Owner')} · {when(e.get('t'))}" + (say(" · агент не отримав", " · not delivered to the agent") if e.get("seq") in lost else "") + "\n\n" + safe(words)
            before = ""
            if files:
                text += "\n\n_" + say("Вкладення: ", "Attachments: ") + ", ".join(files) + "_"
        elif kind == "text":
            before = str(e.get("text") or "")
            text = f"### {say('Агент', 'Agent')} · {when(e.get('t'))}\n\n" + safe(before)
        elif kind == "ask" and e.get("plan"):
            text = f"### {say('План агента', 'The agent’s plan')} · {when(e.get('t'))}\n\n" + safe(e.get("plan_text"), 40_000)
        elif kind == "answer":
            if isinstance(e.get("answers"), dict):
                rows_ = []
                for q, a in e["answers"].items():
                    if secretive(str(q)):        # відповідь на питання про пароль чи код — секрет, хоч би як виглядала
                        a, hidden = HIDDEN, hidden + 1
                    rows_.append(_quote(f"**{safe(q, 2000)}**\n{safe(a, 2000)}"))
                text = "\n>\n".join(rows_)
            else:
                name = safe(asked.get(e.get("req")), 120)
                text = _quote((say("Дозволено", "Allowed") if e.get("allow") else say("Відмовлено", "Denied")) + (f": `{name}`" if name else "") + (f" — {safe(e.get('message'), 2000)}" if e.get("message") else ""))
        elif kind == "error" or kind == "result" and e.get("ok") is False and e.get("text"):
            text = _quote(say("Помилка: ", "Error: ") + safe(e.get("text"), 2000))
        if not text:
            continue
        flush()
        messages += kind in ("user", "text")
        out.append(text)
    flush()
    head = [f"# {safe(title, 200) or say('Розмова', 'Conversation')}",
            say(f"Експорт із Mozok, {when(now or time.time())}. Вивід інструментів не включено; схоже на паролі й ключі замінено на «{HIDDEN}». Імена, адреси й назви файлів лишились — перед тим як ділитися, перегляньте текст.",
                f"Exported from Mozok, {when(now or time.time())}. Tool output is left out; anything that looks like a password or a key is replaced with “{HIDDEN}”. Names, addresses and file names are still here — read the text before you share it.")]
    name = re.sub(r"[^\w\- ]+", "", mask(title, known)).strip().replace(" ", "-")[:60] or "mozok"
    return {"name": name + ".md", "text": "\n\n".join(head + out) + "\n", "messages": messages, "hidden": hidden}


def _leaves(data, name: str = ""):
    """Значення з secrets.local.yaml, які справді є секретами: за назвою ключа на будь-якій глибині. Ім'я користувача чи адреса — не секрет."""
    if isinstance(data, dict):
        for k, v in data.items():
            yield from _leaves(v, f"{name}_{k}")
    elif isinstance(data, list):
        for v in data:
            yield from _leaves(v, name)
    elif isinstance(data, (str, int)) and not isinstance(data, bool) and re.search(r"(?i)pass|pwd|psk|secret|token|key|credential|(?:^|_)(?:pin|code)", name):
        yield str(data)


def known_secrets(facade=None) -> list[str]:
    """Ключі, що лежать у самого ядра: їх приховуємо за точним збігом, як би їх не було записано в тексті."""
    from . import paths
    from .extensions import ext
    out = []
    for name in ("api_token", "agent_token"):
        try:
            out.append((paths.STATE / name).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    try:
        import yaml
        data = yaml.safe_load(paths.SECRETS.read_text(encoding="utf-8")) or {}
        out += list(_leaves(data))
    except Exception:      # noqa: BLE001 — файлу зазвичай немає
        pass
    from . import home
    tg, net = getattr(facade, "telegram", None), getattr(facade, "network", None)
    get = [home.link.token, ext.token, lambda: ext.telegram_creds()[0]]
    get += [lambda name=name: ext.secret(name) for name in list(ext.secrets)]
    get += [tg._app_token] if tg is not None else []
    helper, voice = getattr(facade, "assistant", None), getattr(facade, "voice", None)
    get += [helper.token] if helper is not None else []
    if voice is not None:
        from . import speech
        get += [lambda pid=pid: voice._key(pid) for pid in {**speech.STT, **speech.TTS}]
    get += [lambda rid=r["id"]: net._secret(rid) for r in (net._records() if net is not None else [])]
    for fn in get:
        try:
            out.append(fn())
        except Exception:  # noqa: BLE001 — сховище зайняте чи порожнє: лишаються загальні правила
            pass
    return sorted({x for x in out if isinstance(x, str) and len(x) >= 6}, key=len, reverse=True)
