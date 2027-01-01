"""Кнопки «Дозволити» / «Відхилити» просто в чаті з помічником (AH-351): просили з телефона — там і вирішують.

Для схвалень Mozok узагалі просить окремого бота (AH-170): токен помічника з плагіном тримає сам агент і міг би підмінити запит, який
читає власник. Коли ж бота веде ядро (via = chat), токена агент не має, його слова йдуть звичайним текстом, а кнопки ставить лише ядро.
Тому тут вистачає того самого бота. Сесії з плагіном (via = session) це не стосується: їй лишаються вікно й окремий бот.

Ідуть сюди лише запити власної розмови помічника: про решту агентів людина тут не питала. Перевірка натискання, вигляд запиту й
життя повідомлень — ті самі, що в tg_approve.py. Слухача свого немає: Telegram віддає оновлення одному, і це TgTalk (assistant_chat.py).
Хто власник, каже config.yaml, а його може змінити й агент із файлами, тож діє лише запечатане (Assistant.sealed).

`_conf` міняється лише під `_turn`: посеред надсилання чи натискання воно стале.
"""
from __future__ import annotations


from . import assistant_lights, paths
from .telegram import TelegramError
from .tg_approve import NO_VAULT, REFUSED, TgApprove

OPENED = paths.STATE / "assistant_asks_open.json"
OFF = "Помічник більше не слухає цей чат. Вирішіть запит у вікні Mozok."
WINDOW = "Запит помічника не вдалося показати тут. Його можна вирішити лише у вікні Mozok."
QUIET = 60                       # с: стільки слухач може мовчати (перезапуск, обрив), доки шукати інший шлях


class AssistantAsks(TgApprove):
    name = "assistant_asks"

    def __init__(self, facade, log, assistant, opened=OPENED, **kw):
        self._helper, self._at, self._deaf = assistant, ("", ""), None      # _at — бот і власник, яким надіслано відкрите; _deaf — відколи ніхто не слухає
        super().__init__(facade, log, seal=None, opened=opened, **kw)

    # ---- налаштування: свого файла немає, усе — від помічника ----
    def _load(self, waiting: bool = False) -> tuple[dict, str]:
        return {}, ""

    def _live(self) -> dict:
        h = self._helper
        c = h.conf()
        if not (c.get("enabled") and c.get("owner")) or h.via() != "chat" or h.sealed() != "ok":
            return {}
        return {"enabled": not self.facade.agents.jarvis_paused(), "chat": str(c["owner"]), "delay": 0, "chats": True, "lang": self.facade.config.get("ui.lang", "uk")}

    def token(self) -> str | None:
        return self._helper.token()

    def _heard(self) -> bool:
        """Чи дійде натискання: бота слухаємо ми, а не інша програма й не майстер."""
        t = self._helper.talk
        return bool(t.on and not t.error)

    # ---- які запити наші ----
    def _own(self, rec: dict) -> bool:
        chat = self._helper.talk.chat_id()
        return bool(chat) and chat in ((rec["chat"].meta["id"],) if rec.get("ask") else (rec.get("chat"), *(rec.get("also") or ())))

    def takes(self, rec: dict) -> bool:
        """Чи покаже цей запит помічник: окремий бот схвалень і звичайне сповіщення тоді мовчать."""
        return bool(self._heard() and self.error in ("", REFUSED) and rec["id"] not in self._gaveup and (rec["id"] in self._open or self._own(rec)) and self._live().get("enabled"))

    def asked(self, tool: str, clean: dict, summary: str, chat: str) -> bool:
        """Чи це світло, про яке власник щойно сам попросив у Telegram. Переслане, цитоване й ходи з вікна — не прохання звідси."""
        text = self._helper.talk.asked_for(chat) if tool == "ha_call" and chat and chat == self._helper.talk.chat_id() else ""
        return bool(text and self._helper.lights() and self._live().get("enabled") and assistant_lights.plain(self.facade, clean, summary, text))

    def _pending(self) -> list[dict]:
        gw = getattr(self.facade, "gateway", None)
        rows = (gw.approvals.pending() if gw is not None else []) + self.chats.pending(self._open)
        return [r for r in rows if r["id"] in self._open or self._own(r)]

    def _elsewhere(self, rec: dict) -> bool:
        return False

    # ---- прохід ----
    def tick(self) -> dict:
        if not self._turn.acquire(blocking=False):
            return {}
        try:
            live, token = self._live(), self.token() or ""
            if live and not token:                # сховище паролів мовчить: відкрите лишається, як є, а нове піде іншим шляхом
                self.error = NO_VAULT
                return self._silent()
            if self.error == NO_VAULT:
                self.error = ""
            at = (token, live.get("chat", ""))
            moved = bool(live) and at != self._at
            if self._open and (moved or not live.get("enabled")):
                self._strip(self._at[0], self._tr(OFF))      # ще мовою й ботом, якими надсилали
            if moved and self._at[0]:             # номери повідомлень чужого бота нам нічого не кажуть
                self._stale = []
                self._save_open()
            self._conf = live
            if live:
                self._at, self.changed = at, ""
            if live.get("enabled") and not self._heard():
                return self._silent()
            self._deaf = None
        finally:
            self._turn.release()
        return super().tick()

    def _silent(self) -> dict:
        """Натискання сюди не дійде. Хвилину чекаємо (перезапуск, обрив), далі кнопки гаснуть, а про запит каже звичайне сповіщення."""
        self._deaf = self._deaf or self._now()
        if self._now() - self._deaf >= QUIET:
            if self._open and self._at[0]:
                self._strip(self._at[0], self._tr(OFF))
            self._fallback()
        return {"open": len(self._open)}

    def _listen(self, token: str) -> None:
        """Натискання приносить TgTalk."""

    def pressed(self, token: str, q: dict) -> None:
        with self._turn:                          # повідомлення саме могли дописувати
            if not self.on or token != self._at[0] or not self._live().get("enabled"):
                return
            self._answer(token, q)
        self.wake()

    def _fallback(self, only: set | None = None) -> None:
        """Запит сюди не дійшов. Telegram не взяв саме його — кажемо тут, де вирішити; зв'язку немає — звичайним сповіщенням, по разу."""
        if only:
            try:
                self._api(self._at[0], "sendMessage", {"chat_id": self._at[1], "text": self._tr(WINDOW)})
            except TelegramError as e:
                self.log.info("помічник у Telegram: про запит не сказано: %s", e)
        other = getattr(self.facade, "tg_approve", None)
        if other is not None and other.healthy:       # окремий бот покаже його сам
            return
        for rec in self._pending():
            if not rec.get("ask") and rec["id"] not in self.told and (rec["id"] in only if only else rec["id"] not in self._open and self._due(rec)):
                self.told.add(rec["id"])
                self.facade.gateway.notify_lost(rec)
