"""Підсумок доручення — ще й в особистий чат власника в Telegram (AH-243). Вмикається на кожне доручення окремо.

Куди. Лише в приватний чат, де власник під'єднав схвалення (AH-170): його підтверджено одноразовим кодом і запечатано.
Чат сповіщень не годиться, хоч би й був перепискою: його номер вписано руками, і чий він, Mozok не знає; а канал будинку
читають усі мешканці.

Що. Назва доручення, чим скінчилось і початок останньої відповіді агента. Чужий текст — без розмітки, кожен рядок із
рискою «│», як у запитах на схвалення, невидимі знаки показано, картки посилань вимкнено (картку будує сервер Telegram,
тож він сам відкрив би адресу, яку написав агент). Запуск, що не відбувся, — теж новина: інакше тиша виглядала б як
«нічого не сталося»; та сама причина поспіль удруге не йде.

Невдала доставка запуску не чіпає. Немає зв'язку — пробуємо ще, дедалі рідше, до доби; Telegram відмовив — рядок у
журналі. Підсумок лишається у «Вхідних». Поки сповіщення вимкнено (тихий режим), підсумок чекає.
"""
from __future__ import annotations
import re
import threading

from . import i18n
from .telegram import TelegramError
from .tg_approve import NO_VAULT as SEAL_OFF
from .tg_text import line as _line, visible

MAX_TEXT = 1200                # знаків відповіді агента: решту читають у вікні
RETRY, RETRY_MAX = 120, 3600   # с між спробами: щоразу вдвічі довше
KEEP = 5                       # стільки ненадісланих підсумків одного доручення чекає водночас
STALE = 24 * 3600              # підсумок, старший за добу (ядро не працювало, довгий тихий режим), у Telegram уже не новина
NO_CHAT = "Особистого чату в Telegram ще немає: під'єднайте бота для схвалень. У канал чи групу підсумок не надсилається."
NO_VAULT = "Сховище паролів зараз не відповідає."
LATE = "Підсумок чекав понад добу: сповіщення було вимкнено або Mozok не працював."
HELD = "пропущено: Mozok на паузі"
_END = ("result", "error", "dropped")


def short(text: str, cap: int = MAX_TEXT) -> str:
    """Початок відповіді агента простим текстом: без знаків Markdown, обрізаний по рядку чи слову."""
    raw = str(text or "").replace("\r\n", "\n")
    t = re.sub(r"^[ \t]*```.*$", "", raw[:cap * 4], flags=re.M)
    t = re.sub(r"^[ \t]*#{1,6}[ \t]+", "", t, flags=re.M)
    t = re.sub(r"(?<![\w*])\*\*([^*\n]+)\*\*(?![\w*])", r"\1", t)
    t = re.sub(r"\n{3,}", "\n\n", "\n".join(x.rstrip() for x in visible(t.replace("\t", " ")).splitlines())).strip()
    if len(t) <= cap:
        return t + " …" if raw[cap * 4:].strip() else t
    cut = t[:cap]
    end = max(cut.rfind("\n"), cut.rfind(" "))
    return cut[:end if end > cap * 0.6 else cap].rstrip() + "…"


def outcome(chat, by: str) -> dict | None:
    """Чим скінчився запуск. None — ще працює; {} — власник зупинив сам, це не новина."""
    if chat.busy:
        return None
    rows = list(chat.events)
    first = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["kind"] == "user" and str(rows[i].get("by") or "").startswith(by)), None)
    end = next((e for e in reversed(rows[first + 1:]) if e["kind"] in _END), None) if first is not None else None
    if end is None:
        return None
    said = next((e.get("text") or "" for e in reversed(rows[first + 1:]) if e["kind"] == "text" and not e.get("parent")), "")
    if end.get("budget"):
        return {"fine": False, "why": "Зупинено за бюджетом.", "said": said, "at": end["t"]}
    if end.get("stopped"):
        return {}
    if end["kind"] == "result" and end.get("ok"):
        return {"fine": True, "said": said, "at": end["t"]}
    return {"fine": False, "error": str(end.get("text") or ""), "said": said, "at": end["t"]}


class Digest:
    """Черга ненадісланого лежить у самому дорученні: `tell` — запуски, `told` — останній, що до неї потрапив."""

    def __init__(self, errands, spawn=None):
        self.errands, self.facade, self.log = errands, errands.facade, errands.log
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, name="errand-telegram", daemon=True).start())
        self._one = threading.Lock()
        self._again: dict[str, tuple[int, float]] = {}      # доручення → (невдалих спроб, коли знову)
        self.errors: dict[str, str] = {}                    # доручення → чому останній підсумок не дійшов

    # ---- куди ----
    def _conf(self) -> dict:
        tg = getattr(self.facade, "tg_approve", None)
        return tg._conf if tg is not None and tg._conf.get("chat") else {}

    def describe(self) -> dict:
        c = self._conf()
        return {"error": "" if c else self._why_no(), "to": " · ".join(x for x in (c.get("name"), c.get("bot")) if x)}

    def _why_no(self) -> str:
        """Чату немає — чи він є, та налаштуванням зараз не можна вірити (сховище мовчить, печатка не сходиться)."""
        return getattr(getattr(self.facade, "tg_approve", None), "changed", "") or NO_CHAT

    def _deliver(self, title: str, got: dict) -> None:
        why = self._why_no()                                # раніше за чат: налаштування можуть ожити між двома читаннями
        c = self._conf()
        if not c:
            raise TelegramError(why, 0 if why == SEAL_OFF else 400)      # сховище мовчало на старті ядра: підсумок дочекається
        token = self.facade.tg_approve.token()
        if not token:                                       # сховище мовчить: чат є, тож це минеться
            raise TelegramError(NO_VAULT)
        self.facade.tg_approve._api(token, "sendMessage", {"chat_id": c["chat"], "text": self.render(title, got, c.get("lang") or "uk"),
                                                           "link_preview_options": '{"is_disabled": true}'})

    # ---- що ----
    @staticmethod
    def render(title: str, got: dict, lang: str) -> str:
        tr = lambda s: i18n.tr(s, lang)                     # noqa: E731
        bar = lambda s: "\n".join("│ " + x for x in s.split("\n"))      # noqa: E731
        what = "готово" if got["fine"] else "не запустилось" if got.get("skipped") else "не завершено"
        text = f"{'✅' if got['fine'] else '⚠️'} {tr('Доручення')} «{visible(_line(title))}»: " + tr(what)
        if got.get("why"):
            text += "\n" + visible(_line(tr(got["why"])))[:300]
        if got.get("error"):                                # слова CLI чи його stderr — не Mozok
            text += "\n" + bar(visible(_line(tr(got["error"])))[:300])
        if said := short(got.get("said", "")):
            text += "\n\n" + bar(said)
        return text + "\n\n" + tr("Подробиці — у вікні Mozok, розділ «Доручення»." if got.get("skipped") else "Уся розмова — у вікні Mozok, розділ «Вхідні».")

    def _ready(self, x: dict) -> dict | None:
        """Підсумок запуску з черги; {} — казати нічого, None — ще працює."""
        if not x.get("chat"):
            return {"fine": False, "skipped": True, "why": str(x.get("note") or ""), "at": x["at"]}
        chat = self.facade.chats.chats.get(x["chat"]) if self.facade.chats is not None else None
        if chat is None or self.errands._owner_spoke(chat):      # розмову закрито або власник уже в ній
            return {}
        from .errand_run import BY
        got = outcome(chat, BY)
        return {} if got is None and not chat.busy and self.errands._now() - x["at"] > STALE else got

    # ---- коли ----
    @staticmethod
    def _run(r: dict) -> dict | None:
        """Останній запуск доручення як запис черги."""
        last = r.get("last") or {}
        if last.get("chat"):
            return {"run": last["chat"], "chat": last["chat"], "at": last.get("at") or 0}
        if not last or last.get("ok") is True or last.get("note") == HELD:      # паузу Mozok власник увімкнув сам
            return None
        return {"run": "note:" + str(last.get("note")), "note": last.get("note"), "at": last.get("at") or 0}

    def seen(self, r: dict) -> None:
        """Позначку щойно ввімкнено: про вже завершений запуск не нагадуємо (кликати під замком доручень)."""
        x = self._run(r)
        r.pop("tell", None)
        if x and self._ready(x) is not None:
            r["told"] = x["run"]

    def tick(self) -> None:
        """Кличе двигун завдань одразу після розкладу. Мережа — в окремому потоці, щоб не затримати розклад."""
        ready = dirty = False
        with self.errands._lock:
            for r in self.errands._items:
                if r.get("telegram") is not True:
                    continue
                x = self._run(r)
                if x and x["run"] != r.get("told"):
                    r["tell"], r["told"], dirty = [*(r.get("tell") or []), x][-KEEP:], x["run"], True
                ready = ready or any(self._ready(x) is not None for x in r.get("tell") or [])
            if dirty:
                self.errands._save_quiet()
        if ready and self._one.acquire(blocking=False):
            try:
                self._spawn(self._pass)
            except BaseException:
                self._one.release()
                raise

    def _pass(self) -> None:
        try:
            self._send_all()
        except Exception as e:                              # noqa: BLE001 — Telegram не має зупинити доручення
            self.log.warning("доручення: підсумок у Telegram: %r", e)
        finally:
            self._one.release()

    def _send_all(self) -> None:
        now = self.errands._now()
        with self.errands._lock:
            rows = [(r, r["id"], r["title"], x) for r in self.errands._items if r.get("telegram") is True for x in r.get("tell") or []]
        for r, eid, title, x in rows:
            got = self._ready(x)
            if got is None:
                continue
            tries, after = self._again.get(eid, (0, 0.0))
            if got and now - got["at"] <= STALE:
                if now < after or self.facade.mute_until() is not None:
                    continue
                try:
                    try:
                        self._deliver(title, got)
                    except TelegramError:
                        raise
                    except Exception as e:                  # noqa: BLE001 — одне доручення не тримає решти
                        self.log.warning("доручення: підсумок у Telegram: %r", e)
                        raise TelegramError("Не вдалося надіслати підсумок у Telegram.") from None
                except TelegramError as e:
                    self.errors[eid] = str(e)
                    if e.code in (0, 429) or e.code >= 500:
                        self._again[eid] = (tries + 1, now + max(min(RETRY * 2 ** min(tries, 10), RETRY_MAX), e.after))
                        continue
                    self._lost(title, str(e))
                else:
                    self.errors.pop(eid, None)
            elif got:                                       # добу пробували чи мовчали
                if eid not in self._again:                  # давня помилка іншого підсумку тут ні до чого
                    self.errors[eid] = LATE
                self._lost(title, self.errors.get(eid, LATE))
            self._again.pop(eid, None)
            with self.errands._lock:
                if r in self.errands._items:
                    r["tell"] = [y for y in r.get("tell") or [] if y["run"] != x["run"]]
                    self.errands._save_quiet()

    def _lost(self, title: str, why: str) -> None:
        self.facade.journal.add("ядро", "errand.telegram", False, f"Доручення «{title}»: підсумок не надіслано в Telegram: {why}")
