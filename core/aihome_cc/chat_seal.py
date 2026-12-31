"""Печатка на тому, що розмова робить без запиту (AH-326).

agent_chats.json — звичайний файл: дописаний туди рядок «Bash: …» чи режим «приймати правки» діяв би так, ніби його дав
власник. Тому тут, як і в доручень (errands.py), відбиток дозволів лежить у сховищі паролів (seal.py). Не збігся — жоден
дозвіл не діє, і агент питає знову.

Запис розмов через печатку не зупиняється ніколи: він іде посеред ходу агента. Сховище змовкло або файл не записався —
відбиток і файл розійдуться, і після перезапуску агент просто спитає ще раз. Помилка завжди в цей бік.
"""
from __future__ import annotations
import json
import threading

NAME = "chat_allow"
SAFE_MODES = (None, "", "manual", "plan")      # у цих режимах агент питає про кожну зміну
CHANGED = ("Сталі дозволи розмов не підтверджено печаткою Mozok: жоден із них не діє, агенти знову питають про кожну дію. "
           "Потрібні дайте заново, коли агент спитає")


def payload(rows) -> bytes:
    """Що запечатано: дозволи розмови разом із текою й роллю, для яких їх дали, і режим, у якому питають не про все."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            mode = r.get("mode") if r.get("mode") not in SAFE_MODES else None
            if r.get("allow") or r.get("allow_until") or mode or r.get("role"):
                out.append([r.get("id"), r.get("cwd"), r.get("allow") or [], r.get("allow_until") or {}, mode, r.get("role")])
    return json.dumps(sorted((json.dumps(x, ensure_ascii=True, sort_keys=True) for x in out))).encode("ascii")


def drop(rows) -> bool:
    """Прибрати з розмов усе, що діє без запиту. Чи було що прибирати."""
    found = False
    for r in rows:
        if r.get("allow") or r.get("allow_until") or r.get("mode") not in SAFE_MODES:
            found = True
            r["allow"], r["allow_until"], r["mode"] = [], {}, r["mode"] if r.get("mode") in SAFE_MODES else "manual"
    return found


class ChatSeal:
    def __init__(self, log, seal=None):
        self.log, self.seal = log, seal                   # seal.Seal; None — тести й інструменти без печатки
        self.notes: list[tuple[str, bool, str]] = []      # рядки журналу; забирає ядро
        self.tell = None                                  # журнал, коли ядро вже працює: (дія, ок, текст)
        self._lock = threading.RLock()
        self._sealed: bytes | None = None                 # останній вміст, відомий сховищу
        self._unchecked: bytes | None = None              # сховище на старті мовчало: цей вміст ще звіримо

    def loaded(self, rows) -> None:
        """Розмови щойно прочитано з файла."""
        if self.seal is None or not isinstance(rows, list):
            return
        rows, was = [r for r in rows if isinstance(r, dict)], payload(rows)
        st = self.seal.check(NAME, was)
        if st == "bad":
            self._refuse(rows)
        elif st == "off":
            self._unchecked = was
        elif st == "ok":
            self._sealed = was
        else:                                             # файл ще з версії без печатки: приймаємо один раз
            self._stamp(was)

    def verify(self, metas) -> None:
        """Сховище мовчало на старті: щойно воно озветься, звірити прочитане — раніше, ніж дозвіл спрацює чи його запечатають."""
        if self._unchecked is None:
            return
        with self._lock:
            if self._unchecked is None:
                return
            st = self.seal.check(NAME, self._unchecked)
            if st == "off":
                return
            if st == "bad":
                self._refuse(metas)
            elif st == "ok":
                self._sealed = self._unchecked
            self._unchecked = None

    def saving(self, rows) -> None:
        """Розмови зараз запишуться у файл саме такими."""
        if self.seal is None or self._unchecked is not None:      # неперевіреного не запечатуємо
            return
        now = payload(rows)
        with self._lock:
            if now != self._sealed:
                self._stamp(now)

    def _stamp(self, now: bytes) -> None:
        try:
            self._sealed = now if self.seal.stamp(NAME, now) else None
        except OSError as e:
            self._sealed = None                           # наступний запис спробує ще раз
            self.log.warning("розмови: дозволи не запечатано (%s)", e)

    def _refuse(self, rows) -> None:
        if drop(rows):
            self.log.error("розмови: сталі дозволи не підтверджено печаткою — жоден із них не діє")
            if self.tell is not None:
                self.tell("chat.allow.unsigned", False, CHANGED)
            else:
                self.notes.append(("chat.allow.unsigned", False, CHANGED))
