"""Схвалення запитів агентів із Telegram (AH-170): приватний чат власника з кнопками «Дозволити» / «Відхилити».

Рішення тут рівнозначне рішенню у вікні: разове, ядро саме виконує збережене, підсумок повертається в те саме повідомлення.
Сталого дозволу («Завжди», «На годину») із Telegram дати не можна: це вирішують у вікні.

Кому віримо. Бот — окремий, його вводить людина у вікні; власник — той, хто надіслав ботові одноразовий код особистим
повідомленням. Натискання приймається, лише якщо збіглось усе: номер людини, приватний чат, номер повідомлення, випадковий
ключ кнопки і ТЕКСТ повідомлення — хто має токен бота, міг би переписати текст над справжньою кнопкою, і людина дозволила б
не те, що прочитала. Запит, який не вміщається цілком, кнопки «Дозволити» не має.

Налаштування запечатано (seal.py): змінені не через Mozok не діють. Бота слухаємо лише доки є відкриті повідомлення: Telegram
віддає натискання одному слухачеві, тож бот помічника чи Home Assistant не підходить, і про це кажемо одразу.
"""
from __future__ import annotations
import json
import pathlib
import secrets
import threading
import time
import unicodedata

from . import i18n, paths
from .actions import ORIGIN
from .engines.base import Engine
from .telegram import TelegramError, TelegramSettings, _keyring
from .tg_pair import Pairing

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
BUSY = "Цього бота вже слухає інша програма. Створіть для схвалень окремого бота в @BotFather."
TAKEN = "Це бот помічника: він сам агент і схвалювати запити не може. Створіть окремого бота в @BotFather."
OUTCOME = {"done": "✅ Дозволено", "failed": "⚠️ Дозволено, але не вдалося", "unknown": "⚠️ Дозволено; чи виконалось — невідомо", "approved": "⏳ Дозволено, виконую…",
           "denied": "❌ Відхилено", "expired": "⌛ Час минув, нічого не виконано"}


def visible(s) -> str:
    """Знаки, яких людина не побачить (керівні, перемикачі напряму письма), показуємо: сховати в запиті нічого не можна."""
    return "".join(c if c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else "�" for c in str(s or ""))


def _units(s: str) -> int:
    return len(s.encode("utf-16-le", "replace")) // 2


class TgApprove(Engine):
    name = NAME

    def __init__(self, facade, log, seal=None, state: pathlib.Path = _STATE, opened: pathlib.Path = _OPEN, api=TelegramSettings._api, kr=_keyring,
                 now=time.time, spawn=None):
        super().__init__(facade, log, 30)
        self._file, self._open_file, self._api, self._kr, self._now, self.seal = state, opened, api, kr, now, seal
        self._spawn = spawn or (lambda fn, *a: threading.Thread(target=fn, args=a, name="tg-approve", daemon=True).start())
        self._lock = threading.RLock()       # налаштування й перелік повідомлень
        self._turn = threading.Lock()        # один прохід за раз: перевірка бота не має з'їсти натискання
        self.pair = Pairing(api=api, now=now)
        self.error, self._retry = "", 0.0
        self.changed = False
        self._offset = 0
        self._open: dict[str, dict] = {}     # запит → {message, text, key, chat, allow}; ключі — лише в пам'яті
        self._gaveup: set[str] = set()       # Telegram не прийняв саме це повідомлення: вдруге не шлемо
        self._conf = self._load()
        self._stale = self._load_open()      # повідомлення минулого запуску: їхні кнопки вже мертві

    # ---- налаштування ----
    def _load(self) -> dict:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict) or not raw:
            return {}
        if self.seal is not None and self.seal.check(SEAL, self._payload(raw)) != "ok":
            self.changed = True
            return {}
        return raw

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
        self._conf, self.changed = conf, False

    def _load_open(self) -> list[dict]:
        try:
            raw = json.loads(self._open_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [x for x in raw if isinstance(x, dict) and isinstance(x.get("message"), int) and x.get("chat")][:50] if isinstance(raw, list) else []

    def _save_open(self) -> None:
        try:
            self._open_file.write_text(json.dumps([{"message": o["message"], "chat": o["chat"]} for o in self._open.values()] + self._stale), encoding="utf-8")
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

    def describe(self) -> dict:
        p = self.pair.public()
        c = self._conf
        return {"configured": bool(c.get("chat")), "enabled": self.on, "bot": c.get("bot"), "owner": c.get("name"), "delay": c.get("delay", 60),
                "error": CHANGED if self.changed else self.error, "pair": p and {"bot": p["bot"], "code": p["code"], "found": p["found"]}}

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
                old = self.token()
                try:
                    self._kr().set_password(_SERVICE, _ACCOUNT, c["token"])
                except Exception:             # noqa: BLE001 — текст помилки сховища токена не показуємо
                    raise TelegramError("Не вдалося зберегти токен у сховищі облікових даних Windows.") from None
                try:
                    self._save({"enabled": True, "chat": c["chat"]["id"], "name": c["chat"]["title"][:60], "bot": c["bot"], "delay": self._conf.get("delay", 60), "lang": lang})
                except TelegramError:
                    self._put_back(old)
                    raise
                self._open, self._stale, self._offset, self.error, self._retry, self._gaveup = {}, [], 0, "", 0.0, set()
                self._save_open()
            self._note(actor, f"Схвалення агентів у Telegram під'єднано: {c['bot']}, «{c['chat']['title'][:60]}»")
            self.wake()
        elif body.get("remove"):
            with self._turn:
                self._strip("Схвалення в Telegram вимкнено.")
                self._save({})
                self._put_back(None)
                self.error = ""
            self._note(actor, "Схвалення агентів у Telegram від'єднано")
        elif body.get("test"):
            self._need()
            self._api(self.token(), "sendMessage", {"chat_id": self._conf["chat"], "text": self._tr("Mozok: зв'язок є. Сюди приходитимуть запити агентів на дозвіл.")})
            self.error, self._retry = "", 0.0
        elif isinstance(body.get("enabled"), bool) or body.get("delay") in DELAYS and not isinstance(body.get("delay"), bool):
            self._need()
            conf = dict(self._conf, lang=lang)
            if isinstance(body.get("enabled"), bool):
                conf["enabled"] = body["enabled"]
            else:
                conf["delay"] = body["delay"]
            with self._turn:
                if not conf["enabled"]:
                    self._strip("Схвалення в Telegram вимкнено.")
                self._save(conf)
            self._note(actor, "Схвалення агентів у Telegram: " + ("вимкнено" if not conf["enabled"] else "одразу" if not conf["delay"] else f"якщо не вирішено у вікні за {conf['delay'] // 60} хв"))
            self.wake()
        else:
            with self._turn:
                self.pair.poll()
        return self.describe()

    def _begin(self, token: str) -> None:
        helper = getattr(self.facade, "assistant", None)
        if helper is not None and token and token == helper.token():
            raise TelegramError(TAKEN)
        self.pair.begin(token, private=True)
        try:                                  # другий слухач виявляє себе тим, що Telegram обриває наше очікування
            self._api(token, "getUpdates", {"timeout": 5, "allowed_updates": '["message","callback_query"]'})
        except TelegramError as e:
            self.pair.cancel()
            raise TelegramError(BUSY) if getattr(e, "code", 0) == 409 else e

    def _put_back(self, token: str | None) -> None:
        try:
            if token:
                self._kr().set_password(_SERVICE, _ACCOUNT, token)
            else:
                self._kr().delete_password(_SERVICE, _ACCOUNT)
        except Exception:                     # noqa: BLE001 — немає чого прибирати
            pass

    def _need(self) -> None:
        if not self._conf.get("chat") or not self.token():
            raise TelegramError(CHANGED if self.changed else "Бота для схвалень ще не під'єднано.")

    def _note(self, actor: str, text: str) -> None:
        self.facade.journal.add(actor, "approvals.telegram", True, text)

    def _tr(self, s: str) -> str:
        return i18n.tr(s, self._conf.get("lang") or "uk")

    # ---- повідомлення ----
    def wake(self) -> None:
        self.request_run()

    def render(self, rec: dict) -> tuple[str, bool]:
        """Текст запиту й чи можна дозволити його звідси: рівно те саме, що на картці у вікні."""
        tr = self._tr
        who = str(rec["actor"]).removeprefix("mcp:")
        text = tr("Агент просить дозволу") + f": {who}\n\n{tr(rec['title'])}: {tr(rec['target'])}"
        if rec.get("summary"):
            text += "\n\n" + tr(rec["summary"])
        notes = [tr(e["note"]) for e in rec.get("effects") or [] if e.get("note")]
        if notes:
            text += "\n\n" + tr("Якщо дозволити:") + "".join(f"\n• {n}" for n in notes)
        text = visible(text).strip()
        if _units(text) <= MAX_TEXT:
            return text, True
        return text[:MAX_TEXT // 2 - 200].rstrip() + "…\n\n" + tr("Запит задовгий, щоб показати його тут повністю. Прочитайте й дозвольте його у вікні Mozok."), False

    def _due(self, rec: dict) -> bool:
        age = self._now() - rec["created"]
        return age >= self._conf.get("delay", 60) and ("effects" in rec or age >= EFFECTS_WAIT) and rec["expires"] - self._now() > 15

    def _send(self, token: str, rec: dict) -> None:
        text, allow = self.render(rec)
        key = secrets.token_urlsafe(12)
        row = [{"text": self._tr("Відхилити"), "callback_data": key + ":n"}]
        if allow:
            row.append({"text": self._tr("Дозволити"), "callback_data": key + ":y"})
        got = self._api(token, "sendMessage", {"chat_id": self._conf["chat"], "text": text, "link_preview_options": '{"is_disabled": true}',
                                               "reply_markup": json.dumps({"inline_keyboard": [row]})}).get("result") or {}
        # Текст беремо з відповіді Telegram: він міг прибрати зайві пробіли, а порівнюватимемо саме з тим, що показано.
        self._open[rec["id"]] = {"message": got["message_id"], "chat": self._conf["chat"], "text": got.get("text") or text, "key": key, "allow": allow}
        self._save_open()

    def _edit(self, token: str, o: dict, text: str | None) -> None:
        """Погасити кнопки; text — новий текст повідомлення (None — лишити старий)."""
        try:
            self._api(token, *(("editMessageReplyMarkup", {"chat_id": o["chat"], "message_id": o["message"]}) if text is None
                               else ("editMessageText", {"chat_id": o["chat"], "message_id": o["message"], "text": text, "link_preview_options": '{"is_disabled": true}'})))
        except TelegramError as e:
            if getattr(e, "code", 0) != 400:  # 400 — повідомлення вже видалено чи не змінилось: гасити нема чого
                raise

    def _strip(self, note: str) -> None:
        token = self.token()
        for rid, o in list(self._open.items()):
            try:
                if token:
                    self._edit(token, o, o["text"] + "\n\n" + self._tr(note))
            except TelegramError as e:
                self.log.info("схвалення в Telegram: кнопки не погашено: %s", e)
            self._open.pop(rid, None)
        self._save_open()

    def _outcome(self, rec: dict | None) -> str:
        if rec is None:
            return self._tr("Запит уже не діє.")
        by = str(rec.get("decided_by") or "")
        where = "" if by in ("", "telegram") else f" ({self._tr('пристрій')} «{by[4:]}»)" if by.startswith("web:") else f" ({self._tr('у вікні Mozok')})"
        out = self._tr(OUTCOME.get(rec["state"], OUTCOME["expired"])) + where
        res = visible(self._tr(rec.get("result") or "")).strip() if rec["state"] in ("done", "failed", "unknown") else ""
        return out + (": " + (res[:MAX_RESULT] + ("…" if len(res) > MAX_RESULT else "")) if res else "")

    # ---- прохід ----
    def _interval(self) -> float:
        if not self.on or not self._pending_ids():
            return 1.0 if self._open and self.on else 30.0
        return 1.0 if self._open else 3.0

    def _pending_ids(self) -> list[str]:
        gw = getattr(self.facade, "gateway", None)
        return [r["id"] for r in gw.approvals.pending()] if gw is not None else []

    def tick(self) -> dict:
        if not self.on or self._now() < self._retry or not self._turn.acquire(blocking=False):
            return {}
        try:
            token = self.token()
            if not token:
                raise TelegramError("Токен бота зі сховища облікових даних Windows зник. Під'єднайте бота заново.")
            self._sync(token)
            if self._open:
                self._listen(token)
            self.error = ""
        except TelegramError as e:
            self.error = BUSY if getattr(e, "code", 0) == 409 else str(e)
            self._retry = self._now() + RETRY
            self.log.warning("схвалення в Telegram: %s", self.error)
        finally:
            self._turn.release()
        return {"open": len(self._open)}

    def _sync(self, token: str) -> None:
        while self._stale:
            self._edit(token, self._stale[0], None)
            self._stale.pop(0)
            self._save_open()
        ap = self.facade.gateway.approvals
        pending = {r["id"]: r for r in ap.pending()}
        self._gaveup &= set(pending)
        for rid, o in list(self._open.items()):
            if rid in pending:
                continue
            try:
                rec = ap.get(rid)
            except KeyError:
                rec = None
            if rec is not None and rec["state"] == "approved":
                if not o.get("said"):         # виконується: кнопки гаснуть одразу, підсумок допишемо
                    self._edit(token, o, o["text"] + "\n\n" + self._outcome(rec))
                    o["said"] = True
                continue
            self._edit(token, o, o["text"] + "\n\n" + self._outcome(rec))
            self._open.pop(rid, None)
            self._save_open()
        for rid, rec in pending.items():
            if rid not in self._open and rid not in self._gaveup and self._due(rec):
                try:
                    self._send(token, rec)
                except TelegramError as e:
                    if getattr(e, "code", 0) != 400:
                        raise
                    self._gaveup.add(rid)     # саме цей текст Telegram не бере: решта запитів має йти далі
                    self.log.warning("схвалення в Telegram: запит %s не надіслано: %s", rid, e)

    def _listen(self, token: str) -> None:
        for u in self._api(token, "getUpdates", {"timeout": LONG_POLL, "offset": self._offset, "allowed_updates": '["callback_query"]'}, LONG_POLL + 15).get("result") or []:
            self._offset = max(self._offset, int(u["update_id"]) + 1)
            q = u.get("callback_query")
            if not isinstance(q, dict):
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
        if o is None or o["message"] != m.get("message_id") or verdict not in ("y", "n") or o.get("pressed") or verdict == "y" and not o["allow"]:
            return "Цей запит уже не діє.", None
        if verdict == "y" and m.get("text") != o["text"]:
            self._note("telegram", "Текст запиту в Telegram змінено не ядром: натискання «Дозволити» відкинуто")
            return "Текст цього повідомлення хтось змінив. Вирішіть запит у вікні Mozok.", None
        o["pressed"] = True
        return ("Дозволено, виконую." if verdict == "y" else "Відхилено."), (rid, verdict == "y")

    def _decide(self, rid: str, approve: bool) -> None:
        from .agent_gateway import ASKED_IN, GatewayError
        mark = ORIGIN.set({"approval": rid, "chat": ASKED_IN.get(rid)})
        try:
            self.facade.gateway.decide(rid, approve, "telegram")
        except (GatewayError, KeyError) as e:  # тим часом вирішено у вікні або запит згорів: підсумок покаже наступний прохід
            self.log.info("схвалення в Telegram: %s уже вирішено: %s", rid, e)
        except Exception as e:                # noqa: BLE001
            self.log.warning("схвалення в Telegram: рішення щодо %s не записалось: %r", rid, e)
            if (o := self._open.get(rid)) is not None:
                o["pressed"] = False
        finally:
            ORIGIN.reset(mark)
        self.wake()
