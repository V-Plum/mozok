"""Дозволи інструментів і питання агентів із розмов — у приватний чат власника (AH-305).

Бот, перевірка натискання й життя повідомлень — спільні із запитами на дії Mozok (tg_approve.py); тут лише те, чим запит
розмови інший: що показати, які кнопки й кому віддати відповідь. Показуємо те, що справді виконається, — усі поля виклику, а не
вкорочену картку. Не вміщається цілком або схоже, що всередині пароль чи ключ, — кнопки «Дозволити» немає, а сам секрет до
Telegram не йде. Дозвіл завжди разовий.
"""
from __future__ import annotations
import json
import re

from . import chat_text
from .chat_base import FILE_TOOLS, SHELL_TOOLS, questions_of
from .tg_text import cut, line, units, visible
from .tg_secrets import TooBig, holds_secret, knows, leaves, secret_file

MAX_TEXT = 3500                  # межа Telegram — 4096 знаків UTF-16; решта — запас на підсумок
MAX_BUTTONS = 24
PREFIX = "ask:"
FIELDS = {"command": "команда", "description": "пояснення агента", "reason": "пояснення агента", "file_path": "файл", "notebook_path": "файл", "content": "новий вміст", "old_string": "було",
          "new_string": "стане", "cwd": "тека", "folder": "писати в усю теку", "patch": "зміни", "url": "адреса", "move_to": "перейменувати на"}
LONG = "Запит задовгий, щоб показати його тут повністю. Прочитайте й дозвольте його у вікні Mozok."
SECRET = "Схоже, у запиті є пароль чи ключ: сюди його не надіслано. Прочитайте й вирішіть запит у вікні Mozok."
BLIND = "Агент не показав, що саме зміниться у файлі. Перегляньте запит у вікні Mozok."
BLANK = "Запит майже весь складається з порожніх місць: тут легко щось не помітити. Перегляньте його у вікні Mozok."
WRITE = "Відповісти своїми словами можна у вікні Mozok."


class ChatAsks:
    def __init__(self, facade, tr):
        self.facade, self._tr = facade, tr
        self._seen: dict[str, tuple] = {}        # запит → (розмова, запис): підсумок потрібен і тоді, коли розмова його вже закрила
        self._text: dict[str, tuple] = {}        # запит → готовий текст: дані виклику не міняються
        self._picks: dict[str, dict[int, list[int]]] = {}      # запит → вибрані варіанти, доки відповідь не надіслано

    def clear(self, keep=()) -> None:
        """Запити сюди більше не йдуть: команд і вмісту файлів у пам'яті не тримаємо. keep — на ці вже натиснули, рішення ще в дорозі."""
        self._seen, self._text, self._picks = ({k: v for k, v in memo.items() if k in keep} for memo in (self._seen, self._text, self._picks))

    def forget(self, rid: str) -> None:
        for memo in (self._seen, self._text, self._picks):
            memo.pop(rid, None)

    def _lines(self, text: str) -> list[str]:
        """Рядки значення. Довга порожнеча — позначкою: небезпечний хвіст після неї на телефоні легко не помітити."""
        text = text.replace("\r\n", "\n").replace("⟨", "‹").replace("⟩", "›")      # ці дужки лишаємо собі: позначку підробити не можна
        text = re.sub(r"[^\S\r\n]{40,}", lambda m: f" ⟨{len(m.group(0))} × {self._tr('пробіл' if not m.group(0).strip(' ') else 'порожній знак')}⟩ ", text)
        text = re.sub(r"\n(?:[^\S\n]*\n){5,}", lambda m: f"\n⟨{m.group(0).count(chr(10)) - 1} × {self._tr('порожній рядок')}⟩\n", text)
        return text.replace("\t", "⇥ ").split("\n")

    # ---- запити ----
    def pending(self, open_: dict) -> list[dict]:
        """Запити розмов, що чекають; пам'ять про закриті, повідомлень про які вже немає, прибирається."""
        reg, live = getattr(self.facade, "chats", None), {}
        for chat in list(getattr(reg, "chats", {}).values()):
            with chat.lock:
                live.update({f"{PREFIX}{chat.meta['id']}:{p['req']}": (chat, p) for p in chat.pending.values() if not p["done"]})
        self._seen = {**{k: v for k, v in self._seen.items() if k in open_}, **live}
        for memo in (self._text, self._picks):
            for k in [k for k in memo if k not in self._seen]:
                del memo[k]
        return [self.record(k) for k in live]

    def record(self, rid: str) -> dict | None:
        """Запит у тому самому вигляді, що й запит на дію Mozok. Закритий не людиною (час, перерваний хід) — None."""
        chat, p = self._seen.get(rid) or (None, None)
        if p is None or p["done"] and p.get("by") == "mozok":
            return None
        return {"id": rid, "ask": p, "chat": chat, "state": "pending" if not p["done"] else "done" if p["allow"] else "denied", "decided_by": p.get("by"),
                "created": p["t"], "expires": p["t"] + chat.reg.ask_wait, "effects": []}

    # ---- вигляд ----
    def render(self, rec: dict) -> tuple[str, bool]:
        """Текст запиту й чи можна відповісти на нього звідси."""
        rid, p = rec["id"], rec["ask"]
        if rid not in self._text:
            self._text[rid] = self._fit(rec)
        text, ok = self._text[rid]
        picks = self._picks.get(rid)
        if ok and picks:
            chosen = "; ".join(f"{q + 1} — " + ", ".join(str(i + 1) for i in sorted(got)) for q, got in sorted(picks.items()) if got)
            text += "\n\n" + self._tr("Вибрано") + ": " + (chosen or "—")
        return text, ok

    def _head(self, rec: dict, known) -> str:
        p, chat = rec["ask"], rec["chat"]
        what = "Агент питає" if p.get("question") else "Агент подав план" if p.get("plan") else "Агент просить дозволу"
        return f"{self._tr(what)}: {self._tr('доручення' if chat.is_errand() else 'розмова')} «{cut(chat_text.mask(line(chat.meta.get('title')), known), 150)}»"

    def _call(self, rec: dict) -> str:
        p, data = rec["ask"], rec["ask"].get("data")
        if p.get("plan") and isinstance(data, dict) and isinstance(data.get("plan"), str):
            rest = {k: v for k, v in data.items() if k != "plan"}
            return "\n".join("│ " + x for x in self._lines(data["plan"].strip())) + ("\n\n" + self._fields(rest) if rest else "")
        tool, codex = str(p.get("tool") or ""), getattr(rec["chat"], "PROVIDER", "") == "codex"
        # У командного рядка й Codex «description» і «reason» — слова агента, у решти інструментів — такі самі дані, як усі.
        out = f"{line(tool)}\n" + self._fields(data, tool in SHELL_TOOLS or codex and not tool.startswith("mcp__"))
        diff = getattr(data, "diff", None)       # Codex: правка — дифом; коли він неповний, поруч є сам текст правки
        if diff and "patch" not in data:
            out += f"\n│ {self._tr('зміни')}:" + "".join("\n│ │ " + x for row in diff["lines"] for x in self._lines(row))
        if (p.get("shown") or {}).get("replaces"):
            out += "\n\n" + self._tr("Такий файл уже є: його вміст буде замінено.")
        if not (codex and isinstance(data, dict) and data.get("cwd")):      # у Codex «cwd» — справжня тека команди; деінде це може бути лише слово агента
            out += f"\n\n{self._tr('Тека розмови')}: {line(rec['chat'].meta.get('cwd'))}"
        return out

    def _fields(self, data, words: bool = False) -> str:
        rows = []
        for key, value in leaves(data):
            stem, _, last = key.rpartition(".")
            name = (stem + ": " if stem else "") + self._tr(FIELDS[last]) if last in FIELDS and (words or last not in ("description", "reason")) else key
            body = self._lines(value) if value else [self._tr("(порожньо)")]
            rows += [f"│ {line(name)}: {body[0]}"] if len(body) == 1 else [f"│ {line(name)}:", *("│ │ " + x for x in body)]
        return "\n".join(rows)

    def _question(self, p: dict) -> str:
        qs, out = questions_of(p["raw"]), []
        for n, q in enumerate(qs, 1):
            rows = [f"│ {str(n) + '. ' if len(qs) > 1 else ''}{line(q.get('header')) + ': ' if q.get('header') else ''}{line(q['question'])}" + (f" ({self._tr('можна кілька')})" if q.get("multiSelect") else "")]
            for i, o in enumerate(self._options(q), 1):
                rows.append(f"│ {i}) {o['label']}" + (f" — {line(o['description'])}" if o.get("description") else ""))
                rows += ["│ │ " + x for x in self._lines(o["preview"])] if o["preview"] else []
            out.append("\n".join(rows))
        return "\n\n".join(out) + "\n\n" + self._tr(WRITE)

    @staticmethod
    def _options(q: dict) -> list[dict]:
        """Варіанти так, як їх рахує й вікно; назва — одним рядком."""
        return [{"label": line(o.get("label")) if isinstance(o, dict) else line(o), "description": o.get("description") if isinstance(o, dict) else "", "preview": str(o.get("preview") or "") if isinstance(o, dict) else ""} for o in q["options"]]

    def _fit(self, rec: dict) -> tuple[str, bool]:
        p, data = rec["ask"], rec["ask"].get("data")
        what = p["raw"] if p.get("question") else data
        try:
            known = chat_text.known_secrets(self.facade)
            head = self._head(rec, known)
        except Exception:                         # noqa: BLE001 — не перевірили: вважаємо, що секрет є
            return visible(self._tr("Агент чекає на відповідь")) + "\n\n" + self._tr(SECRET), False
        bare = visible(head).strip() + "\n\n"
        if p.get("tool") in FILE_TOOLS and secret_file(data):
            return bare + self._tr(SECRET), False
        try:
            leaves(what)                          # розмір — до того, як щось будувати
            diff = getattr(data, "diff", None) or {}
            body = self._question(p) if p.get("question") else self._call(rec)
            if knows(body, known) or holds_secret(what, known, "\n".join(diff.get("lines") or [])):
                return bare + self._tr(SECRET), False
        except TooBig:
            return bare + self._tr(LONG), False
        except Exception:                         # noqa: BLE001
            return bare + self._tr(SECRET), False
        if getattr(data, "blind", False):
            return bare + self._tr(BLIND), False
        blank = sum(sum(map(str.isspace, x.lstrip("│ \t⇥"))) for x in body.split("\n"))      # відступ на початку рядка — звичайна річ
        if blank > 200 and blank > len(body) * 0.6:      # суцільна порожнеча: те, що між нею, на телефоні легко проґавити
            return bare + self._tr(BLANK), False
        text = visible(head + "\n\n" + body).strip()
        if units(text) <= MAX_TEXT:
            return text, True
        return cut(text, MAX_TEXT // 2).rstrip() + "\n\n" + self._tr(LONG), False

    # ---- кнопки ----
    def rows(self, rec: dict, key: str, allow: bool) -> list[list[dict]]:
        p, b = rec["ask"], lambda text, code: {"text": text, "callback_data": f"{key}:{code}"}
        no = b(self._tr("Пропустити" if p.get("question") else "Доопрацювати" if p.get("plan") else "Відхилити"), "n")
        if not allow:
            return [[no]]
        if not p.get("question"):
            return [[no, b(self._tr("Затвердити" if p.get("plan") else "Дозволити"), "y")]]
        qs = questions_of(p["raw"])
        opts = [self._options(q) for q in qs]
        if not all(opts) or sum(map(len, opts)) > MAX_BUTTONS or any(not o["label"] for os in opts for o in os) or len({q["question"] for q in qs}) < len(qs):
            return [[no]]                         # є питання без варіантів або два однакові: на всі разом звідси не відповісти
        many = len(qs) > 1
        out = [[b(visible(f"{f'{q + 1}.' if many else ''}{i + 1}) {o['label']}")[:48], f"o{q}.{i}")] for q, os in enumerate(opts) for i, o in enumerate(os)]
        picks = self._picks.get(rec["id"]) or {}
        return out + [[no] + ([b(self._tr("Надіслати"), "s")] if not self._at_once(qs) and all(picks.get(q) for q in range(len(qs))) else [])]

    @staticmethod
    def _at_once(qs: list[dict]) -> bool:
        return len(qs) == 1 and not qs[0].get("multiSelect")

    def press(self, rec: dict, code: str) -> tuple[str, dict | None]:
        """Що сказати на натискання й відповідь, яку воно означає (None — ще вибирають)."""
        p, rid = rec["ask"], rec["id"]
        if code == "n":
            return ("Пропущено." if p.get("question") else "Повернено на доопрацювання." if p.get("plan") else "Відхилено."), {"allow": False}
        if code == "y":
            return ("План затверджено." if p.get("plan") else "Дозволено, виконую."), {"allow": True}
        qs = questions_of(p["raw"])
        picks = self._picks.setdefault(rid, {})
        if code != "s":
            q, i = (int(x) for x in code[1:].split("."))
            if self._at_once(qs):
                picks[q] = [i]
            else:
                have = picks.get(q) or []
                picks[q] = [x for x in have if x != i] if i in have else [*have, i] if qs[q].get("multiSelect") else [i]
                return "Вибрано. Коли готово, натисніть «Надіслати».", None
        if not all(picks.get(q) for q in range(len(qs))):
            return "Дайте відповідь на кожне питання або пропустіть їх усі.", None
        return "Відповідь надіслано.", {"allow": True, "answers": {str(q): [self._options(qs[q])[i]["label"] for i in sorted(got)] for q, got in picks.items()}}

    def decide(self, rid: str, act: dict) -> None:
        chat, p = self._seen[rid]
        chat.answer(p["req"], act["allow"], "", "telegram", answers=act.get("answers"))
        if p.get("plan"):
            self.facade.journal.add("telegram", "chats.plan", True, f"Розмова «{chat.meta['title']}»: план агента " + ("затверджено" if act["allow"] else "повернено на доопрацювання"))

    def outcome(self, rec: dict) -> str:
        p, yes = rec["ask"], rec["state"] == "done"
        if p.get("question"):
            if yes and p.get("by") != "telegram":      # свої слова з вікна (там може бути й пароль) до Telegram не йдуть
                return "✅ " + self._tr("Відповідь дано")
            said = visible(line("; ".join((p.get("answers") or {}).values())))
            return f"✅ {self._tr('Відповідь')}: {cut(said, 400)}" if yes else "❌ " + self._tr("Питання пропущено")
        if p.get("plan"):
            return "✅ " + self._tr("План затверджено") if yes else "↩️ " + self._tr("План повернено на доопрацювання")
        return self._tr("✅ Дозволено" if yes else "❌ Відхилено")
