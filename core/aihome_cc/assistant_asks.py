"""Кнопки «Дозволити» / «Відхилити» просто в чаті з помічником (AH-351): просили з телефона — там і вирішують.

Для схвалень Mozok узагалі просить окремого бота (AH-170): токен помічника з плагіном тримає сам агент і міг би підмінити запит, який
читає власник. Коли ж бота веде ядро (via = chat), токена агент не має, його слова йдуть звичайним текстом, а кнопки ставить лише ядро.
Тому тут вистачає того самого бота. Сесії з плагіном (via = session) це не стосується: їй лишаються вікно й окремий бот.

Ідуть сюди лише запити власної розмови помічника: про решту агентів людина тут не питала. Перевірка натискання, вигляд запиту й
життя повідомлень — ті самі, що в tg_approve.py. Слухача свого немає: Telegram віддає оновлення одному, і це TgTalk (assistant_chat.py).
"""
from __future__ import annotations

from . import paths
from .telegram import TelegramError
from .tg_approve import TgApprove

OPENED = paths.STATE / "assistant_asks_open.json"
OFF = "Помічника зупинено. Вирішіть запит у вікні Mozok."
LIGHTS = ("light.turn_on", "light.turn_off", "light.toggle")
WINDOW = "Запит помічника не вдалося показати тут. Його можна вирішити лише у вікні Mozok."


class AssistantAsks(TgApprove):
    name = "assistant_asks"

    def __init__(self, facade, log, assistant, opened=OPENED, **kw):
        self._helper, self._at = assistant, ("", "")      # _at — бот і власник, яким надіслано відкрите
        super().__init__(facade, log, seal=None, opened=opened, **kw)

    # ---- налаштування: свого файла немає, усе — від помічника ----
    def _load(self, waiting: bool = False) -> tuple[dict, str]:
        return {}, ""

    @property
    def _conf(self) -> dict:
        h = self._helper
        c = h.conf()
        if not (c.get("enabled") and c.get("owner")) or self.facade.agents.jarvis_paused() or h.via() != "chat":
            return {}
        return {"enabled": True, "chat": str(c["owner"]), "delay": 0, "chats": True, "lang": self.facade.config.get("ui.lang", "uk")}

    @_conf.setter
    def _conf(self, _v) -> None:
        pass

    def token(self) -> str | None:
        return self._helper.token()

    # ---- які запити наші ----
    def _own(self, rec: dict) -> bool:
        chat = self._helper.talk.chat_id()
        return bool(chat) and (rec["chat"].meta["id"] if rec.get("ask") else rec.get("chat")) == chat

    def takes(self, rec: dict) -> bool:
        """Чи покаже цей запит помічник: окремий бот схвалень і звичайне сповіщення тоді мовчать."""
        return rec["id"] in self._open or self.on and not self.error and rec["id"] not in self._gaveup and self._own(rec)

    def asked(self, tool: str, clean: dict, summary: str, chat: str) -> bool:
        """Ввімкнути чи вимкнути названі світильники на пряме прохання власника: людина щойно це написала, питати вдруге нема про що.
        Переслане й цитоване — чужі слова, хід, початий у вікні, — не прохання звідси; усе, про що є застереження («⚠»), питаємо."""
        return bool(tool == "ha_call" and chat and chat == self._helper.talk.chat_id() and self._helper.talk.direct and self.on and self._helper.lights()
                    and clean.get("service") in LIGHTS and clean.get("entities") and all(str(e).startswith("light.") for e in clean["entities"]) and not summary.startswith("⚠"))

    def _pending(self) -> list[dict]:
        gw = getattr(self.facade, "gateway", None)
        rows = (gw.approvals.pending() if gw is not None else []) + self.chats.pending(self._open)
        return [r for r in rows if r["id"] in self._open or self._own(r)]

    def _elsewhere(self, rec: dict) -> bool:
        return False

    # ---- прохід ----
    def tick(self) -> dict:
        c = self._conf
        now = (self.token() or "", c["chat"]) if c else ("", "")
        if self._open and now != self._at and (not c or now[0]) and self._turn.acquire(blocking=False):      # зупинили або бот чи власник інші; сховище, що мовчить, — не причина
            try:
                self._strip(self._at[0], self._tr(OFF))
            finally:
                self._turn.release()
        if c and now[0]:
            self._at = now
        return super().tick()

    def _listen(self, token: str) -> None:
        """Натискання приносить TgTalk."""

    def pressed(self, token: str, q: dict) -> None:
        with self._turn:                          # повідомлення саме могли дописувати
            if not self.on or token != self._at[0]:
                return
            self._answer(token, q)
        self.wake()

    def _fallback(self, only: set | None = None) -> None:
        if only:                                  # Telegram не взяв саме цей запит; без зв'язку сказати однаково нема як
            try:
                self._api(self._at[0], "sendMessage", {"chat_id": self._at[1], "text": self._tr(WINDOW)})
            except TelegramError as e:
                self.log.info("помічник у Telegram: про запит не сказано: %s", e)
