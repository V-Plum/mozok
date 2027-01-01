"""Печатка одного файла стану, коли сховище паролів мовчить на старті (AH-332).

Seal (seal.py) відповідає про файл один раз. Якщо сховище саме тоді мовчало, файл приймають неперевіреним, і далі дві небезпеки:
дозвіл, підкинутий у файл, діє, хоча сховище вже ожило; а перший же запис запечатав би його разом із рештою. Тому тут:

  * `check` і `state` запам'ятовують вміст, про який сховище промовчало;
  * `again` питає про нього знову й віддає відповідь один раз: власник печатки кличе це перед кожною зміною (force) і щоразу,
    коли збирається на прочитане спертись (тоді сховище турбуємо не частіше, ніж раз на EVERY секунд);
  * `stamp` до відповіді не запечатує нічого;
  * `owe` — відповідь уже є, а запечатати правдивий файл не вдалось (диск, сховище): `again` згодом поверне REDO, «запиши ще раз».

Сховище може й не відмовити, а довго мовчати. Тому там, де питає цикл подій ядра, працює `Background`: сховище чекає окремий
потік і без замка власника, а цикл бере те, що відомо зараз.

Що робити з відповіддю BAD, вирішує власник печатки: прибирає те, що прийшло з файла, і каже про це в журналі.
"""
from __future__ import annotations
import threading
import time

from .seal import BAD, NEW, OFF, OK, SealDown      # noqa: F401 — власники печатки беруть стани звідси

REDO = "redo"                              # файл звірено раніше, але він досі без печатки: переписати
EVERY = 15                                 # стільки секунд між запитаннями під час читання
DOWN = "Сховище паролів Windows зараз не відповідає: зміну не збережено. Спробуйте ще раз."


class FileSeal:
    """Виклики — під замком того, чия це печатка. seal=None — тести й інструменти без печатки."""

    def __init__(self, seal, name: str, clock=time.monotonic):
        self.seal, self.name, self._clock = seal, name, clock
        self._ask = None                   # запитання, на яке сховище ще не відповіло
        self._got: tuple | None = None     # (запитання, відповідь) із фонового потоку: забере again
        self._owed = False
        self._at = 0.0

    @property
    def waiting(self) -> bool:
        return self._ask is not None or self._owed

    @property
    def due(self) -> bool:
        """Чи час спитати знову."""
        return self.waiting and not 0 <= self._clock() - self._at < EVERY

    def check(self, payload: bytes) -> str:
        """Seal.check: відбиток лише в сховищі."""
        return self._first(lambda: self.seal.check(self.name, payload))

    def state(self, payload: bytes, got) -> str:
        """Seal.state: відбиток і у файлі. Файла немає — got=None: BAD, якщо його колись запечатали, інакше NEW."""
        return self._first(lambda: self.seal.state(self.name, payload, got))

    def _first(self, ask) -> str:
        self._ask, self._got, self._owed = None, None, False
        if self.seal is None:
            return OFF
        st = ask()
        if st == OFF:
            self._ask, self._at = ask, self._clock()
        return st

    def peek(self) -> None:
        """Спитати сховище наперед, без замка власника: відповідь забере again."""
        ask = self._ask
        if ask is None or self._got is not None:
            return
        st = ask()
        if st == OFF:
            self._at = self._clock()
        else:
            self._got = (ask, st)

    def again(self, force: bool = False) -> str | None:
        """Відповідь про файл, прийнятий неперевіреним: OK, NEW або BAD, рівно раз. None — питати нема про що або сховище досі мовчить."""
        if self._ask is None:
            if not self._owed or not (force or self.due):
                return None
            self._owed = False
            return REDO
        got, self._got = self._got, None
        if got is not None and got[0] is self._ask:
            st = got[1]
        elif not (force or self.due):
            return None
        else:
            st = self._ask()
        if st == OFF:
            self._at = self._clock()
            return None
        self._ask = None
        return st

    def owe(self) -> None:
        """Файл звірено, а записати його з печаткою не вдалось: again нагадає."""
        self._owed, self._at = self.seal is not None, self._clock()

    def stamp(self, payload: bytes) -> str | None:
        """Seal.stamp, але не для неперевіреного: тоді None (файл пишеться без печатки) або SealDown, якщо сховище за цей запуск
        уже відповідало, — такий файл наступний старт прийняв би за підмінений."""
        if self.seal is None:
            return None
        if self._ask is not None:
            if self.seal.alive:
                raise SealDown(DOWN)
            return None
        return self.seal.stamp(self.name, payload)


class Background:
    """Звірка для тих, кому чекати не можна: властивості, які питає цикл подій."""

    def __init__(self):
        self._thread: threading.Thread | None = None

    def nudge(self, seals, verify) -> None:
        if any(s.due for s in seals) and not (self._thread and self._thread.is_alive()):
            def work():
                for s in seals:
                    if s.due:
                        s.peek()
                verify()
            self._run(work)

    def _run(self, work) -> None:
        self._thread = threading.Thread(target=work, name="file-seal", daemon=True)
        self._thread.start()
