"""Схвалення запитів агентів із Telegram (AH-170): приватний чат власника з кнопками «Дозволити» / «Відхилити».

Рішення тут рівнозначне рішенню у вікні: разове, ядро саме виконує збережене, підсумок повертається в те саме повідомлення.
Сталого дозволу («Завжди», «На годину») із Telegram дати не можна: це вирішують у вікні.

Кому віримо. Бот — окремий, його вводить людина у вікні; власник — той, хто надіслав ботові одноразовий код особистим
повідомленням; він рівний вікну, тож вирішує й запити «написати іншому агентові». Натискання «Дозволити» приймається, лише
якщо збіглось усе: номер людини, приватний чат, номер повідомлення, випадковий ключ кнопки, ТЕКСТ, його оформлення й самі
кнопки — хто має токен бота, міг би переписати текст, сховати рядок під «спойлер» чи поміняти підписи кнопок, і людина
дозволила б не те, що прочитала. Запит, який не вміщається цілком, кнопки «Дозволити» не має. Слова агента йдуть із
рискою «│» на початку рядка: видати їх за слова Mozok не можна.

Налаштування запечатано (seal.py): змінені не через Mozok не діють. Бота слухаємо лише доки є відкриті повідомлення: Telegram
віддає натискання одному слухачеві, тож бот помічника чи Home Assistant не підходить, і про це кажемо одразу.
"""
from __future__ import annotations
import json
import pathlib
import secrets
import re
import threading
import time

from . import i18n, paths
from .actions import ORIGIN
from .approval_origin import origin_of
from .engines.base import Engine
from .telegram import TelegramError, TelegramSettings, _keyring
from .tg_chats import ChatAsks, PREFIX as ASK
from .tg_opinion import CODE as OPINION, THERE, TgOpinion
from .tg_pair import Pairing, same_bot
from .tg_text import line as _line, units as _units, visible

NAME = "tg_approve"
SEAL = "tg_approve"
DELAYS = (0, 60, 300)            # с: доки запит можна встигнути вирішити у вікні, телефон мовчить
LONG_POLL = 4
RETRY = 60
EFFECTS_WAIT = 8                 # с: «що сталося б» рахується вже після появи запиту
MAX_TEXT = 3500                  # межа Telegram — 4096 знаків UTF-16; решта — запас на підсумок
MAX_RESULT = 400
_SERVICE, _ACCOUNT = "Mozok", "approvals-bot-token"
_STATE = paths.STATE / "tg_approve.json"
_OPEN = paths.STATE / "tg_approve_open.json"
CHANGED = "Налаштування схвалень у Telegram змінено не через Mozok: вони не діють. Під'єднайте бота заново."
AGAIN = 60                       # с між спробами, доки сховище паролів мовчить
NO_VAULT = "Сховище облікових даних Windows недоступне: схвалення в Telegram поки не діють."
REFUSED = "Telegram не прийняв одне з повідомлень. Цей запит можна вирішити лише у вікні Mozok."
SAME = "Цього бота вже під'єднано. Щоб змінити власника, спершу від'єднайте його."
LEFT = "Схвалення від'єднано, але токен бота лишився у сховищі облікових даних Windows. Відкличте його в @BotFather."
DEAD = "Цей запит уже не діє. Якщо нижче є новіше повідомлення, дивіться його."
BUSY = "Цього бота вже слухає інша програма. Створіть для схвалень окремого бота в @BotFather."
TAKEN = "Це бот помічника: він сам агент і схвалювати запити не може. Створіть окремого бота в @BotFather."
OUTCOME = {"done": "✅ Дозволено", "failed": "⚠️ Дозволено, але не вдалося", "unknown": "⚠️ Дозволено; чи виконалось — невідомо", "approved": "⏳ Дозволено, виконую…",
           "denied": "❌ Відхилено", "expired": "⌛ Час минув, нічого не виконано"}


def _shown(m: dict) -> tuple:
    """Що людина бачить у повідомленні: текст, оформлення, велика картка посилання, підписи кнопок і що за ними."""
    rows = (m.get("reply_markup") or {}).get("inline_keyboard") or []
    return m.get("text"), m.get("entities") or [], m.get("link_preview_options") or {}, [[(b.get("text"), b.get("callback_data")) for b in r] for r in rows]


def _lost(e: TelegramError) -> bool:
    """Не це повідомлення погане, а сам чат недосяжний."""
    return getattr(e, "code", 0) != 400 or bool(re.search(r"chat not found|peer_id_invalid|user (is deactivated|not found)|chat_id is empty", str(e), re.I))


class TgApprove(Engine):
    name = NAME

    def __init__(self, facade, log, seal=None, state: pathlib.Path = _STATE, opened: pathlib.Path = _OPEN, api=TelegramSettings._api, kr=_keyring,
                 now=time.time, spawn=None):
        super().__init__(facade, log, 30)
        self._file, self._open_file, self._api, self._kr, self._now, self.seal = state, opened, api, kr, now, seal
        self._spawn = spawn or (lambda fn, *a: threading.Thread(target=fn, args=a, name="tg-approve", daemon=True).start())
        self._turn = threading.Lock()        # один прохід за раз: перевірка бота не має з'їсти натискання
        self.pair = Pairing(api=api, now=now)
        self.error, self._retry, self._fails = "", 0.0, 0
        self.changed: str                    # чому збережені налаштування не діють
        self._unsure = False                 # файла немає, а сховище мовчить: чи його не стерли, ще спитаємо (AH-332)
        self.told: set[str] = set()          # про ці запити вже сказано звичайним сповіщенням
        self._offset = 0
        self._open: dict[str, dict] = {}     # запит → {message, chat, shown, body, key, allow}; ключі — лише в пам'яті
        self.chats = ChatAsks(facade, self._tr)      # дозволи й питання розмов (AH-305)
        self.opinion = TgOpinion(facade, self._tr, now)      # друга думка про запит (AH-328)
        self._gaveup: set[str] = set()       # Telegram не прийняв саме це повідомлення: вдруге не шлемо
        self._conf, self.changed = self._load()
        self._again = now() + AGAIN          # сховище мовчало на старті: коли спитати ще раз
        self._stale = self._load_open()      # повідомлення минулого запуску: їхні кнопки вже мертві

    # ---- налаштування ----
    def _load(self, waiting: bool = False) -> tuple[dict, str]:
        """(налаштування, чому збережені не діють). waiting — ми вже чекаємо на сховище: зайнятий на мить файл цього не скасовує."""
        self._unsure = False
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            gone = self.seal.missing(SEAL) if self.seal is not None else False
            self._unsure = gone is None
            return {}, CHANGED if gone else ""
        except OSError:
            return {}, NO_VAULT if waiting else CHANGED
        except ValueError:
            raw = None
        if not isinstance(raw, dict):         # зіпсований файл — не те саме, що «ще не під'єднували»
            return {}, CHANGED
        st = self.seal.check(SEAL, self._payload(raw)) if self.seal is not None else "ok"
        if st != "ok" and (raw or st == "bad"):
            return {}, NO_VAULT if st == "off" else CHANGED
        self._unsure = st == "off"           # порожнє замість налаштувань: так само спитаємо згодом
        return raw, ""

    def _wait_vault(self) -> None:
        """Сховище паролів на старті не відповіло (AH-310): налаштування цілі, лише не перевірені. Раз на хвилину питаємо
        знову; зіпсованої печатки це не стосується — з нею вирішує людина. Поки під'єднують бота, не вмикаємось: цей самий бот
        забрав би код собі."""
        if not (self.changed == NO_VAULT or self._unsure) or self._now() < self._again or self.pair.public() is not None or not self._turn.acquire(blocking=False):
            return
        try:
            if (self.changed == NO_VAULT or self._unsure) and self.pair.public() is None:      # поки чекали черги, людина могла взятись під'єднувати бота
                self._again = self._now() + AGAIN
                self._conf, self.changed = self._load(waiting=True)
                if self._conf and not self.changed:
                    if getattr(self.facade, "gateway", None) is not None:      # про ці вже сказано звичайним сповіщенням
                        self.told |= {r["id"] for r in self.facade.gateway.approvals.pending()}
                    self.log.info("схвалення в Telegram: сховище паролів відповіло, налаштування знову діють")
        finally:
            self._turn.release()

    @staticmethod
    def _payload(conf: dict) -> bytes:
        return json.dumps(conf, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def _save(self, conf: dict) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._file.with_suffix(".tmp")
        try:
            if self.seal is not None and self.seal.stamp(SEAL, self._payload(conf)) is None:
                raise TelegramError("Сховище облікових даних Windows недоступне: налаштування не збережено.")
            tmp.write_text(json.dumps(conf, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
        except OSError:
            raise TelegramError("Налаштування не записались на диск. Спробуйте ще раз.") from None
        self._conf, self.changed, self._unsure, self._retry, self._fails = conf, "", False, 0.0, 0

    def _load_open(self) -> list[dict]:
        try:
            raw = json.loads(self._open_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [x for x in raw if isinstance(x, dict) and isinstance(x.get("message"), int) and x.get("chat")][:50] if isinstance(raw, list) else []

    def _save_open(self) -> None:
        try:
            self._open_file.write_text(json.dumps([{"message": o["message"], "chat": o["chat"], "request": rid} for rid, o in self._open.items()] + self._stale), encoding="utf-8")
        except OSError as e:                  # гірше не стане: ключі кнопок однаково живуть лише в пам'яті
            self.log.info("схвалення в Telegram: перелік повідомлень не записано: %r", e)

    def token(self) -> str | None:
        try:
            return self._kr().get_password(_SERVICE, _ACCOUNT) or None
        except Exception:                     # noqa: BLE001
            return None

    @property
    def on(self) -> bool:
        return bool(self._conf.get("enabled") and self._conf.get("chat"))

    @property
    def with_chats(self) -> bool:
        """Чи йдуть сюди й запити розмов (AH-305). Хто під'єднав бота раніше, на команди й правки в Telegram не погоджувався: вмикає сам."""
        return self._conf.get("chats") is True

    @property
    def healthy(self) -> bool:
        """Запит справді дійде: інакше шлюз каже про нього звичайним сповіщенням."""
        return self.on and not self.error

    def describe(self) -> dict:
        p = self.pair.public()
        c = self._conf
        return {"configured": bool(c.get("chat")), "enabled": self.on, "bot": c.get("bot"), "owner": c.get("name"), "delay": c.get("delay", 60), "chats": self.with_chats,
                "error": self.changed or self.error, "pair": p and {"bot": p["bot"], "code": p["code"], "found": p["who"]}}

    # ---- під'єднання й зміни: лише з вікна ----
    def set(self, body: dict, actor: str, lang: str = "uk") -> dict:
        if body.get("cancel"):
            self.pair.cancel()
        elif isinstance(body.get("token"), str):
            with self._turn:
                self._begin(body["token"].strip())
        elif body.get("save"):
            with self._turn:
                c = self.pair.take()
                self._other(c["token"])       # поки чекали коду, цього бота могли віддати помічникові
                old = self.token()
                self._strip(old, "Схвалення в Telegram під'єднано заново.")
                try:
                    self._kr().set_password(_SERVICE, _ACCOUNT, c["token"])
                except Exception:             # noqa: BLE001 — текст помилки сховища токена не показуємо
                    raise TelegramError("Не вдалося зберегти токен у сховищі облікових даних Windows.") from None
                try:
                    self._save({"enabled": True, "chat": c["chat"]["id"], "name": c["chat"]["title"][:60], "bot": c["bot"], "delay": self._conf.get("delay", 60), "chats": self._conf.get("chats", not self._conf.get("chat")), "lang": lang})
                except TelegramError:
                    self._put_back(old)
                    raise
                self._open, self._stale, self._offset, self.error, self._gaveup = {}, [], 0, "", set()
                self._save_open()
            self._note(actor, f"Схвалення агентів у Telegram під'єднано: {c['bot']}, «{c['chat']['title'][:60]}»")
            self.wake()
        elif body.get("remove"):
            with self._turn:
                token, off = self.token(), self._tr("Схвалення в Telegram вимкнено.")
                self._save({})
                self._strip(token, off)
                self._stale, self.error = [], ""      # без токена гасити більше нічим
                self._save_open()
                gone = self._put_back(None)
            self._note(actor, "Схвалення агентів у Telegram від'єднано")
            if not gone:
                raise TelegramError(LEFT)
        elif body.get("test"):
            self._need()
            self._api(self.token(), "sendMessage", {"chat_id": self._conf["chat"], "text": self._tr("Mozok: зв'язок є. Сюди приходитимуть запити агентів на дозвіл.")})
            self.error, self._retry, self._fails = "", 0.0, 0
        elif isinstance(body.get("chats"), bool):
            self._need()
            with self._turn:
                self._need()
                self._save(dict(self._conf, chats=body["chats"], lang=lang))
                if not body["chats"]:         # запити на дії Mozok прийдуть наново
                    self._strip(self.token(), self._tr("Запити розмов сюди більше не йдуть. Якщо нижче є новіше повідомлення, дивіться його."))
            self._note(actor, "Дозволи й питання розмов у Telegram: " + ("увімкнено" if body["chats"] else "вимкнено"))
            self.wake()
        elif isinstance(body.get("enabled"), bool) or body.get("delay") in DELAYS and not isinstance(body.get("delay"), bool):
            self._need()
            with self._turn:
                self._need()                  # поки чекали черги, бота могли від'єднати
                conf = dict(self._conf, lang=lang)
                if isinstance(body.get("enabled"), bool):
                    conf["enabled"] = body["enabled"]
                else:
                    conf["delay"] = body["delay"]
                self._save(conf)
                self._offset = 0              # вимкненим він міг пролежати тиждень, а тоді Telegram нумерує заново
                if not conf["enabled"]:
                    self._strip(self.token(), self._tr("Схвалення в Telegram вимкнено."))
            self._note(actor, "Схвалення агентів у Telegram: " + ("вимкнено" if not conf["enabled"] else "одразу" if not conf["delay"] else f"якщо не вирішено у вікні за {conf['delay'] // 60} хв"))
            self.wake()
        else:
            with self._turn:
                self.pair.poll()
        return self.describe()

    def _begin(self, token: str) -> None:
        self._other(token)
        if self.on and token == self.token():  # код і натискання загубилися б одне через одного
            raise TelegramError(SAME)
        try:                                  # другий слухач виявляє себе тим, що Telegram обриває наше очікування
            self.pair.begin(token, private=True)
            self._api(token, "getUpdates", {"timeout": 5, "offset": self.pair.offset, "allowed_updates": '["message","callback_query"]'})
        except TelegramError as e:
            self.pair.cancel()
            raise TelegramError(BUSY) if getattr(e, "code", 0) == 409 else e

    def _other(self, token: str) -> None:
        helper = getattr(self.facade, "assistant", None)
        if helper is not None and same_bot(token, helper.token()):
            raise TelegramError(TAKEN)

    def _put_back(self, token: str | None) -> bool:
        """Повернути давній токен або прибрати нинішній. False — сховище не послухалось."""
        try:
            if token:
                self._kr().set_password(_SERVICE, _ACCOUNT, token)
            else:
                self._kr().delete_password(_SERVICE, _ACCOUNT)
        except Exception:                     # noqa: BLE001 — може, просто немає чого прибирати: перевіряємо нижче
            pass
        try:
            return (self._kr().get_password(_SERVICE, _ACCOUNT) or None) == token
        except Exception:                     # noqa: BLE001
            return False

    def _need(self) -> None:
        if not self._conf.get("chat") or not self.token():
            raise TelegramError(self.changed or "Бота для схвалень ще не під'єднано.")

    def _note(self, actor: str, text: str) -> None:
        self.facade.journal.add(actor, "approvals.telegram", True, text)

    def _tr(self, s: str) -> str:
        return i18n.tr(s, self._conf.get("lang") or "uk", plugins=False)

    # ---- повідомлення ----
    def wake(self) -> None:
        self.request_run()

    def render(self, rec: dict) -> tuple[str, bool]:
        """Текст запиту, друга думка про нього, якщо є, і чи можна дозволити його звідси."""
        text, allow = self._request(rec)
        return self.opinion.add(rec, text, self._conf.get("lang") or "uk", allow), allow

    def _request(self, rec: dict) -> tuple[str, bool]:
        """Рівно те саме, що на картці у вікні."""
        if rec.get("ask"):
            return self.chats.render(rec)
        tr = self._tr
        who = _line(i18n.tr_actor(rec["actor"], self._conf.get("lang") or "uk")).removeprefix("mcp:")
        text = tr("Агент просить дозволу") + f": {who}\n\n{_line(tr(rec['title']))}: {_line(tr(rec['target']))}"
        if rec.get("summary"):                # тут бувають слова агента: кожен рядок із рискою, порожні підряд — один
            text += "\n\n" + "\n".join("│ " + x for x in re.sub(r"\n\s*\n+", "\n\n", "\n".join(str(tr(rec["summary"])).splitlines()).strip()).split("\n"))
        notes = [_line(tr(e["note"])) for e in rec.get("effects") or [] if e.get("note")]
        if notes:
            text += "\n\n" + tr("Якщо дозволити") + f" ({tr('стан на')} {time.strftime('%H:%M', time.localtime(rec['created']))}):" + "".join(f"\n• {n}" for n in notes)
        text = visible(text).strip()
        if _units(text) <= MAX_TEXT:
            return text, True
        return text[:MAX_TEXT // 2 - 200].rstrip() + "…\n\n" + tr("Запит задовгий, щоб показати його тут повністю. Прочитайте й дозвольте його у вікні Mozok."), False

    def _due(self, rec: dict) -> bool:
        age = self._now() - rec["created"]
        return age >= self._conf.get("delay", 60) and ("effects" in rec or age >= EFFECTS_WAIT) and rec["expires"] - self._now() > 15

    def _put(self, token: str, rec: dict, o: dict | None = None) -> None:
        """Надіслати запит або (o) доповнити вже надісланий: «що сталося б» могло порахуватись пізніше."""
        body, allow = self.render(rec)
        key = o["key"] if o else secrets.token_urlsafe(12)
        row = [{"text": self._tr("Відхилити"), "callback_data": key + ":n"}]
        if allow:
            row.append({"text": self._tr("Дозволити"), "callback_data": key + ":y"})
        rows = self.chats.rows(rec, key, allow) if rec.get("ask") else [row]
        if allow and (ask := self.opinion.button(rec, key)):
            rows = [ask, *rows]               # зверху: коли цей ряд зникне, «Дозволити» не стане під палець на його місце
        p = {"chat_id": self._conf["chat"], "text": body, "link_preview_options": '{"is_disabled": true}', "reply_markup": json.dumps({"inline_keyboard": rows})}
        if o:
            o["next"] = body                  # відповідь на зміну може загубитись, а людина вже бачитиме новий текст
        got = self._api(token, "editMessageText", dict(p, message_id=o["message"])) if o else self._api(token, "sendMessage", p)
        got = got.get("result") if isinstance(got.get("result"), dict) else {}
        # Вигляд беремо з відповіді Telegram: він міг прибрати зайві пробіли, а порівнюватимемо саме з тим, що показано.
        shown = _shown({"text": body, "reply_markup": {"inline_keyboard": rows}, **got})
        codes = {b["callback_data"].partition(":")[2] for r in rows for b in r}
        if o:
            o.pop("next", None)
            o["codes"] = codes
            o.update(was=[*o.get("was", []), o["shown"]][-12:], shown=shown, body=body, allow=allow)      # людина могла натиснути й на давнішому вигляді
            return
        self._open[rec["id"]] = {"message": got["message_id"], "chat": self._conf["chat"], "shown": shown, "body": body, "key": key, "allow": allow, "codes": codes}
        self._save_open()

    def _edit(self, token: str, o: dict, text: str | None) -> None:
        """Погасити кнопки; text — новий текст повідомлення (None — лишити старий)."""
        try:
            self._api(token, *(("editMessageReplyMarkup", {"chat_id": o["chat"], "message_id": o["message"]}) if text is None
                               else ("editMessageText", {"chat_id": o["chat"], "message_id": o["message"], "text": text, "link_preview_options": '{"is_disabled": true}'})))
        except TelegramError as e:
            if getattr(e, "code", 0) != 400:  # 400 — повідомлення вже видалено чи не змінилось: гасити нема чого
                raise
            if text is not None and not re.search(r"not modified|not found|can't be edited", str(e), re.I):      # новий текст не взято: хоч кнопки погасити
                self._edit(token, o, None)

    def _strip(self, token: str | None, note: str) -> None:
        """Погасити все відкрите. Перша ж невдача спиняє: решту погасить наступний прохід, а вікно не чекає хвилинами."""
        keep = {rid for rid, o in self._open.items() if o.get("pressed")}
        for rid, o in list(self._open.items()):
            try:
                if token:
                    self._edit(token, o, o["body"] + "\n\n" + note)
            except TelegramError as e:
                self.log.info("схвалення в Telegram: кнопки не погашено: %s", e)
                self._stale = [{"message": x["message"], "chat": x["chat"], "request": r} for r, x in self._open.items()] + self._stale
                self._open.clear()
                break
            self._open.pop(rid, None)
        self.chats.clear(keep)
        self._save_open()

    def _where(self, rec: dict) -> str:
        by = str(rec.get("decided_by") or "")
        return "" if by in ("", "telegram") else f" ({self._tr('пристрій')} «{by[4:]}»)" if by.startswith("web:") else f" ({self._tr('у вікні Mozok')})"

    def _outcome(self, rec: dict | None) -> str:
        if rec is None:
            return self._tr("Запит уже не діє.")
        if rec.get("ask"):
            return self.chats.outcome(rec) + self._where(rec)
        out = self._tr(OUTCOME.get(rec["state"], OUTCOME["expired"])) + self._where(rec)
        res = visible(self._tr(rec.get("result") or "")).strip() if rec["state"] in ("done", "failed", "unknown") else ""
        return out + (": " + (res[:MAX_RESULT] + ("…" if len(res) > MAX_RESULT else "")) if res else "")

    # ---- прохід ----
    def _interval(self) -> float:
        if not self.on or not self._pending_ids():
            return 1.0 if self._open and self.on else 30.0
        return 1.0 if self._open else 3.0

    def _pending_ids(self) -> list[str]:
        return [r["id"] for r in self._pending()]

    def _pending(self) -> list[dict]:
        """Усе, що чекає на власника: запити на дії Mozok і (якщо ввімкнено) дозволи й питання розмов."""
        gw = getattr(self.facade, "gateway", None)
        return (gw.approvals.pending() if gw is not None else []) + (self.chats.pending(self._open) if self.with_chats else [])

    def _closing(self) -> bool:
        return bool(getattr(getattr(self.facade, "lifecycle", None), "closing", None))

    def tick(self) -> dict:
        self.pair.public()                    # код, якого не дочекались, разом із токеном із пам'яті зникає
        self._wait_vault()
        work = self.on or self._stale and self._conf.get("chat")      # вимкнено без зв'язку: погасити кнопки ще треба
        if not work or self._closing() or self._now() < self._retry or not self._turn.acquire(blocking=False):
            return {}
        try:
            token = self.token()
            if not token:
                raise TelegramError("Токен бота зі сховища облікових даних Windows зник. Під'єднайте бота заново.")
            self._put_out(token)
            if self.on:
                self._sync(token)
                if self._open:
                    self._listen(token)
                elif self._offset:            # після тижня тиші Telegram нумерує заново з випадкового місця: давній номер з'їв би натискання
                    self._api(token, "getUpdates", {"timeout": 0, "limit": 1, "offset": self._offset, "allowed_updates": '["callback_query"]'})
                    self._offset = 0
            self.error, self._fails = REFUSED if self._gaveup else "", 0
        except TelegramError as e:
            code = getattr(e, "code", 0)
            self.error = BUSY if code == 409 else str(e)
            self._fails += 1                  # збій мережі минає за секунди, а натискання чекає
            self._retry = self._now() + (max(getattr(e, "after", 0), 5) if code == 429 else RETRY if code else min(RETRY, 5 * 2 ** (self._fails - 1)))
            self.log.warning("схвалення в Telegram: %s", self.error)
            self._fallback()
        finally:
            self._turn.release()
        return {"open": len(self._open)}

    def _fallback(self, only: set | None = None) -> None:
        """Запити, які сюди не дійшли, — звичайним сповіщенням, якщо його ввімкнено. По разу."""
        say = getattr(self.facade.gateway, "notify_lost", None) if getattr(self.facade, "gateway", None) is not None else None
        for rec in self.facade.gateway.approvals.pending() if say else []:
            if rec["id"] not in self._open and rec["id"] not in self.told and self._due(rec) and (only is None or rec["id"] in only):
                self.told.add(rec["id"])
                say(rec)

    def _record(self, rid) -> dict | None:
        if str(rid).startswith(ASK):
            return self.chats.record(rid)
        try:
            return self.facade.gateway.approvals.get(rid)
        except KeyError:
            return None

    def _put_out(self, token: str) -> None:
        """Повідомлення минулого запуску. У файлі лише номери, тому текст складаємо заново із самого запиту."""
        while self._stale:
            o = self._stale[0]
            rec = self._record(o["request"]) if o.get("request") else None
            if str(o["chat"]) == str(self._conf.get("chat")):
                self._edit(token, o, None if rec is None or rec["state"] == "pending" else self.render(rec)[0] + "\n\n" + self._outcome(rec))
            self._stale.pop(0)
            self._save_open()

    def _sync(self, token: str) -> None:
        pending = {r["id"]: r for r in self._pending()}
        self._gaveup &= set(pending)
        self.told &= set(pending)
        for rid, o in list(self._open.items()):
            if rid in pending:
                if not o.get("pressed") and self.render(pending[rid])[0] != o["body"]:
                    try:
                        self._put(token, pending[rid], o)
                    except TelegramError as e:
                        if _lost(e):
                            raise
                        if "not modified" in str(e):  # минулого разу зміна пройшла, загубилась відповідь: який вигляд насправді, не знаємо — шлемо наново
                            self._edit(token, o, None)
                            self._open.pop(rid, None)
                            continue
                        o["body"], o["allow"] = self.render(pending[rid])[0], False      # показати нове не вдалось: дозволити наосліп не можна
                continue
            rec = self._record(rid)
            if rec is not None and rec["state"] == "approved":
                if not o.get("said"):         # виконується: кнопки гаснуть одразу, підсумок допишемо
                    self._edit(token, o, o["body"] + "\n\n" + self._outcome(rec))
                    o["said"] = True
                continue
            self._edit(token, o, o["body"] + "\n\n" + self._outcome(rec))
            self._open.pop(rid, None)
            self._save_open()
        for rid, rec in pending.items():
            if rid not in self._open and rid not in self._gaveup and self._due(rec):
                try:
                    self._put(token, rec)
                except TelegramError as e:
                    if _lost(e):
                        raise
                    self._gaveup.add(rid)     # саме цей текст Telegram не бере: решта запитів має йти далі
                    self.log.warning("схвалення в Telegram: запит %s не надіслано: %s", rid, e)
                    self._fallback({rid})

    def _listen(self, token: str) -> None:
        for u in self._api(token, "getUpdates", {"timeout": LONG_POLL, "offset": self._offset, "allowed_updates": '["callback_query"]'}, LONG_POLL + 15).get("result") or []:
            self._offset = max(self._offset, int(u["update_id"]) + 1)
            q = u.get("callback_query")
            if not isinstance(q, dict) or self._closing():      # ядро вже зупиняється: почате обірвалось би посередині
                continue
            say, act = self._press(q)
            try:
                self._api(token, "answerCallbackQuery", {"callback_query_id": q.get("id"), "text": self._tr(say)[:190]})
            except TelegramError as e:        # відповідь на натискання — лише чемність; рішення від неї не залежить
                self.log.info("схвалення в Telegram: відповідь на натискання не пішла: %s", e)
            if act:
                self._spawn(self._decide, *act)

    def _press(self, q: dict) -> tuple[str, tuple | None]:
        """Що сказати на натискання й чи є що вирішувати."""
        who, m = q.get("from") or {}, q.get("message") or {}
        chat, owner = m.get("chat") or {}, str(self._conf["chat"])
        if str(who.get("id")) != owner or who.get("is_bot") or chat.get("type") != "private" or str(chat.get("id")) != owner:
            self.log.warning("схвалення в Telegram: натискання не від власника відкинуто")
            return "Це може вирішити лише власник.", None
        key, _, verdict = str(q.get("data") or "").partition(":")
        rid, o = next(((r, o) for r, o in self._open.items() if secrets.compare_digest(o["key"].encode(), key.encode())), (None, None))
        if o is not None and verdict == OPINION and OPINION not in o["codes"] and o["message"] == m.get("message_id") and o["allow"] and not o.get("pressed") \
                and (self._record(rid) or {}).get("state") == "pending":
            return THERE, None                # другий дотик до кнопки, якої вже немає: запит при цьому живий
        if o is None or o["message"] != m.get("message_id") or verdict not in o["codes"] or o.get("pressed") or verdict != "n" and not o["allow"]:
            return DEAD, None
        rec = self._record(rid)
        if (rec or {}).get("state") != "pending":      # щойно вирішено у вікні
            return DEAD, None
        shown = _shown(m)
        if shown != o["shown"]:
            if shown in o.get("was", []) or o.get("next") and str(shown[0]).strip() == o["next"].strip():      # ми самі саме доповнювали текст, коли людина натискала
                if verdict != "n":
                    return "Запит щойно доповнено. Прочитайте його ще раз.", None
            else:
                self._note("telegram", "Повідомлення із запитом у Telegram змінено не ядром: відкличте токен бота в @BotFather")
                if verdict != "n":
                    return "Це повідомлення хтось змінив. Вирішіть запит у вікні Mozok.", None
        if verdict == OPINION:
            return self.opinion.press(rid) or DEAD, None
        if rid.startswith(ASK):
            say, act = self.chats.press(rec, verdict)
            o["pressed"] = act is not None    # варіанти ще вибирають: кнопки живі
            return say, act and (rid, act)
        o["pressed"] = True
        return ("Дозволено, виконую." if verdict == "y" else "Відхилено."), (rid, verdict == "y")

    def _decide(self, rid: str, approve: bool | dict) -> None:
        from .agent_gateway import GatewayError
        mark = ORIGIN.set({"chat": rid.split(":")[1]} if rid.startswith(ASK) else origin_of(self.facade.gateway.approvals, rid))
        try:
            if isinstance(approve, dict):     # запит розмови
                self.chats.decide(rid, approve)
            else:
                self.facade.gateway.decide(rid, approve, "telegram")
        except Exception as e:                # noqa: BLE001 — вирішено у вікні, запит згорів або рішення не записалось
            self.log.info("схвалення в Telegram: рішення щодо %s не прийнято: %r", rid, e if not isinstance(e, GatewayError) else str(e))
            o = self._open.get(rid)
            if o is not None and (self._record(rid) or {}).get("state") == "pending":
                o["pressed"] = False          # кнопки ще живі: кажемо, що натиснути треба знову
                try:
                    self._api(self.token(), "sendMessage", {"chat_id": o["chat"], "text": self._tr("Рішення не записалось, запит ще чекає. Натисніть кнопку ще раз.")})
                except TelegramError:
                    pass
        finally:
            ORIGIN.reset(mark)
            if rid.startswith(ASK) and rid not in self._open:      # тим часом вимкнули: підсумок дописувати вже нікуди
                self.chats.forget(rid)
        self.wake()
