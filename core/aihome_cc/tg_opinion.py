"""Друга думка в повідомленні з кнопками (AH-328): кнопка «Друга думка» і сам текст думки.

Чат приватний, і запит із даними виклику в ньому вже є, тож думку туди можна слати — але лише тоді, коли сам запит показано там
повністю. Запит із паролем сюди не йде, а другий агент його бачить і може переказати самим значенням, якого вже не впізнати.
Так само й зі словами розмови. Тоді, або коли думка сама схожа на секрет, кажемо лише, що вона є у вікні. Слів агента, що просить, сюди не додаємо. Думка —
теж чужий текст: один рядок із рискою, щоб не видати себе за слова Mozok. Кнопок «Дозволити» вона не додає й не прибирає.
"""
from __future__ import annotations

import logging

from . import chat_text
from .second_opinion import TIMEOUT, OpinionError
from .tg_secrets import holds_secret, knows
from .tg_text import line, units

CODE = "q"                               # код кнопки; «y», «n», «s» і «o…» — зайняті (tg_chats.py)
ROOM = 3560                              # знаків на запит разом із думкою: далі ще має вміститись підсумок (межа Telegram — 4096)
STALE = TIMEOUT + 30                     # довше другий агент не думає: ядро перезапускалось
HEAD = {"against": "Друга думка — проти", "doubts": "Друга думка — є сумніви", "fine": "Друга думка — заперечень немає"}
FAILED = "Друга думка не вийшла."
THERE = "Другу думку вже спитано: шукайте її в цьому повідомленні."
ASKED = "Питаю другого агента. Думка з'явиться в цьому повідомленні."
IN_WINDOW = "прочитайте її у вікні Mozok"


class TgOpinion:
    def __init__(self, facade, tr, now):
        self.facade, self._tr, self._now = facade, tr, now
        self._safe: dict[str, tuple[str, bool]] = {}      # запит → (текст думки, чи можна його сюди): запит перемальовується щосекунди

    def _state(self, rec: dict) -> tuple[str, dict]:
        op = (rec["ask"].get("opinion") if rec.get("ask") else rec.get("opinion")) or {}
        st = op.get("state") or "none"
        return ("failed" if st == "running" and not -2 < self._now() - (op.get("at") or 0) < STALE else st), op

    def _clean(self, rid: str, text: str, why: str) -> bool:
        if self._safe.get(rid, ("",))[0] != text:
            try:
                known = chat_text.known_secrets(self.facade)
                heard = f"{getattr(self.facade, 'opinions').words(rid)}\n{why}"
                ok = not any(knows(x, known) or holds_secret({"text": x}, known, x) for x in (text, heard))
            except Exception:             # noqa: BLE001 — не перевірили: вважаємо, що секрет є
                ok = False
            while len(self._safe) > 60:
                self._safe.pop(next(iter(self._safe)))
            self._safe[rid] = (text, ok)
        return self._safe[rid][1]

    def add(self, rec: dict, body: str, lang: str, whole: bool = True) -> str:
        """Запит разом із думкою про нього. whole — запит показано тут повністю."""
        st, op = self._state(rec)
        if st == "running":
            extra = self._tr("Другий агент перевіряє запит…")
        elif st == "failed":
            extra = self._tr(FAILED)
        elif st == "done":
            head, text = self._tr(HEAD.get(op.get("verdict"), HEAD["doubts"])), line(op.get("en" if lang == "en" else "uk"))
            extra = f"{head}:\n│ {text}"
            if not whole or not self._clean(rec["id"], text, str(op.get("why") or "")) or units(body) + units(extra) + 2 > ROOM:
                extra = f"{head}: {self._tr(IN_WINDOW)}"
        else:
            return body
        return f"{body}\n\n{extra}"

    def button(self, rec: dict, key: str) -> list[dict]:
        """Ряд із кнопкою або порожньо: думка вже є, її вимкнено чи питати нікого."""
        ops = getattr(self.facade, "opinions", None)
        if ops is None or (rec.get("ask") or {}).get("question") or self._state(rec)[0] not in ("none", "failed") or ops.mode() == "off" or not ops.available():
            return []
        return [{"text": self._tr("Друга думка"), "callback_data": f"{key}:{CODE}"}]

    def press(self, rid: str) -> str | None:
        """Що сказати на натискання; None — запиту вже немає."""
        try:
            self.facade.opinions.ask(rid)
        except OpinionError as e:
            return str(e)
        except KeyError:
            return None
        except Exception as e:                # noqa: BLE001 — натискання не має лишитись без відповіді
            logging.getLogger("aihome_cc").warning("друга думка з Telegram: %r", e)
            return FAILED
        return ASKED
