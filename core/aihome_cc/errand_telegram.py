"""Підсумок доручення — ще й в особистий чат власника в Telegram (AH-243). Вмикається на кожне доручення окремо.

Куди. Лише в особистий чат: той, де власник під'єднав схвалення (AH-170), а коли його немає — у чат сповіщень, якщо це
переписка з людиною, а не група чи канал. Канал будинку читають усі мешканці, тому туди підсумок не йде ніколи.

Що. Назва доручення, чим скінчилось і початок останньої відповіді агента. Це чужий текст: без розмітки, кожен рядок із
рискою «│», як у запитах на схвалення, невидимі знаки показано, картки посилань вимкнено (картку будує сервер Telegram,
тож він сам відкрив би адресу, яку написав агент).

Невдала доставка запуску не чіпає: кілька спроб, далі рядок у журналі й позначка на дорученні. Підсумок лишається у
«Вхідних». Поки сповіщення вимкнено (тихий режим), підсумок чекає.
"""
from __future__ import annotations
import re
import threading

from . import i18n
from .telegram import TelegramError
from .tg_approve import _line, visible

MAX_TEXT = 1200                # знаків відповіді агента: решту читають у вікні
RETRY, TRIES = 120, 5          # с між спробами; після останньої — рядок у журналі
STALE = 24 * 3600              # підсумок, старший за добу (ядро не працювало, довгий тихий режим), у Telegram уже не новина
NO_CHAT = "Особистого чату в Telegram ще немає: під'єднайте бота для схвалень. У канал чи групу підсумок не надсилається."
_END = ("result", "error", "dropped")


def short(text: str, cap: int = MAX_TEXT) -> str:
    """Початок відповіді агента простим текстом: без знаків Markdown, обрізаний по рядку чи слову."""
    t = re.sub(r"^\s*```.*$", "", str(text or ""), flags=re.M)
    t = re.sub(r"^[ \t]*#{1,6}[ \t]+", "", t, flags=re.M)
    t = re.sub(r"\*\*(\S(?:.*?\S)?)\*\*", r"\1", t)
    t = re.sub(r"\n\s*\n+", "\n\n", visible(t.replace("\r\n", "\n").replace("\t", " "))).strip()
    if len(t) <= cap:
        return t
    cut = t[:cap]
    end = max(cut.rfind("\n"), cut.rfind(" "))
    return cut[:end if end > cap * 0.6 else cap].rstrip() + "…"


def outcome(chat, by: str) -> tuple[bool, str, str, float] | None:
    """Чим скінчився запуск: (вийшло, причина, останні слова агента, коли). None — ще працює."""
    if chat.busy:
        return None
    rows = list(chat.events)
    first = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["kind"] == "user" and str(rows[i].get("by") or "").startswith(by)), None)
    end = next((e for e in reversed(rows[first + 1:]) if e["kind"] in _END), None) if first is not None else None
    if end is None:
        return None
    said = next((e.get("text") or "" for e in reversed(rows[first + 1:]) if e["kind"] == "text" and not e.get("parent")), "")
    if end["kind"] == "result" and end.get("ok") and not end.get("stopped"):
        return True, "", said, end["t"]
    why = "Зупинено за бюджетом." if end.get("budget") else "Хід зупинено." if end.get("stopped") else str(end.get("text") or "")
    return False, why, said, end["t"]


class Digest:
    def __init__(self, errands, spawn=None):
        self.errands, self.facade, self.log = errands, errands.facade, errands.log
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, name="errand-telegram", daemon=True).start())
        self._one = threading.Lock()
        self._tries: dict[str, tuple[str, int, float]] = {}      # доручення → (запуск, спроб, коли знову)
        self.errors: dict[str, str] = {}                         # доручення → чому останній підсумок не дійшов

    # ---- куди ----
    def target(self) -> tuple[str, str, str] | None:
        """(токен, чат, мова) особистого чату власника."""
        tg = getattr(self.facade, "tg_approve", None)
        conf = tg._conf if tg is not None else {}
        if conf.get("chat"):
            token = tg.token()
            if token:
                return token, str(conf["chat"]), conf.get("lang") or "uk"
        notes = getattr(self.facade, "telegram", None)
        token, chat, _ = notes.creds() if notes is not None else (None, None, "")
        if token and re.fullmatch(r"\d+", str(chat or "")):      # номер групи чи каналу від'ємний, назва каналу — з «@»
            return token, str(chat), conf.get("lang") or "uk"
        return None

    # ---- що ----
    @staticmethod
    def key(r: dict) -> str | None:
        """Про який запуск мова: один запуск — одне повідомлення."""
        last = r.get("last") or {}
        return f"at:{last.get('at')}" if last.get("ok") is False else last.get("chat")

    def finished(self, r: dict) -> tuple | None:
        """Підсумок запуску, про який ще не сказано; ("skip",) — казати нічого."""
        last = r.get("last") or {}
        if last.get("ok") is False:
            return False, str(last.get("note") or ""), "", last.get("at") or 0
        chat = self.facade.chats.chats.get(last.get("chat")) if self.facade.chats is not None else None
        if chat is None or self.errands._owner_spoke(chat):      # розмову закрито або власник уже в ній
            return ("skip",)
        from .errands import BY
        return outcome(chat, BY)

    @staticmethod
    def render(title: str, got: tuple, lang: str) -> str:
        fine, why, said, _ = got
        tr = lambda s: i18n.tr(s, lang)                          # noqa: E731
        text = f"{'✅' if fine else '⚠️'} {tr('Доручення')} «{visible(_line(title))}»: " + tr("готово" if fine else "не завершено")
        if why:
            text += "\n" + visible(_line(tr(why)))[:300]
        said = short(said)
        if said:
            text += "\n\n" + "\n".join("│ " + x for x in said.split("\n"))
        return text + "\n\n" + tr("Уся розмова — у вікні Mozok, розділ «Вхідні».")

    # ---- коли ----
    def seen(self, r: dict) -> None:
        """Позначку щойно ввімкнено: про вже завершений запуск не нагадуємо (кликати під замком доручень)."""
        if self.key(r) and self.finished(r) is not None:
            r["told"] = self.key(r)

    def tick(self) -> None:
        """Кличе двигун завдань: чи є що надіслати. Мережа — в окремому потоці, щоб не затримати розклад."""
        with self.errands._lock:
            wait = any(r.get("telegram") and self.key(r) and r.get("told") != self.key(r) for r in self.errands._items)
        if wait and self._one.acquire(blocking=False):
            try:
                self._spawn(self._pass)
            except BaseException:
                self._one.release()
                raise

    def _pass(self) -> None:
        try:
            self._send_all()
        except Exception as e:                                   # noqa: BLE001 — Telegram не має зупинити доручення
            self.log.warning("доручення: підсумок у Telegram: %r", e)
        finally:
            self._one.release()

    def _send_all(self) -> None:
        now = self.errands._now()
        with self.errands._lock:
            rows = [(r, r["id"], r["title"], self.key(r)) for r in self.errands._items if r.get("telegram") and self.key(r) and r.get("told") != self.key(r)]
        for r, eid, title, key in rows:
            got = self.finished(r)
            if got is None:
                continue
            if got[0] == "skip" or now - got[3] > STALE:
                self._told(r, key)
                continue
            run, tries, after = self._tries.get(eid, (key, 0, 0.0))
            tries, after = (tries, after) if run == key else (0, 0.0)
            if now < after or self.facade.mute_until() is not None:
                continue
            to = self.target()
            try:
                if to is None:
                    raise TelegramError(NO_CHAT, 400)
                self.facade.telegram._api(to[0], "sendMessage", {"chat_id": to[1], "text": self.render(title, got, to[2]), "link_preview_options": '{"is_disabled": true}'})
            except TelegramError as e:
                tries += 1
                self.errors[eid] = str(e)
                if tries < TRIES and e.code not in (400, 401, 403, 404):      # ці коди повтором не лікуються
                    self._tries[eid] = (key, tries, now + max(RETRY, e.after))
                    continue
                self.facade.journal.add("ядро", "errand.telegram", False, f"Доручення «{title}»: підсумок не надіслано в Telegram: {e}")
            else:
                self.errors.pop(eid, None)
            self._tries.pop(eid, None)
            self._told(r, key)

    def _told(self, r: dict, key: str) -> None:
        with self.errands._lock:
            if r in self.errands._items:
                r["told"] = key
                self.errands._save_quiet()
