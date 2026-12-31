"""Печатка на тому, що розмова робить без запиту (AH-326).

agent_chats.json — звичайний файл: дописаний туди рядок «Bash: …» чи режим «приймати правки» діяв би так, ніби його дав
власник. Тому тут, як і в доручень (errands.py), відбиток дозволів лежить у сховищі паролів (seal.py). Не збігся — жоден
дозвіл не діє, і агент питає знову.

Роль розмови (AH-235) не міняється від створення, тому в кожної розмови свій підпис номера й ролі, у самому файлі: стерта чи
дописана роль видна саме в тій розмові, і вона не запускається, доки людина у вікні не підтвердить, що це за розмова
(`unsure`): підпис зникає й без зловмисника — сховище мовчало, файл повернули з копії чи поправила давніша версія. Спільного відбитка тут не досить: він не каже, чий рядок
змінено.

Запис розмов через печатку не зупиняється ніколи: він іде посеред ходу агента. Сховище змовкло або файл не записався —
відбиток і файл розійдуться, і після перезапуску агент просто спитає ще раз. Помилка завжди в цей бік.

Замок `lock` береться після замка реєстру й до замка розмови; під замком розмови його брати не можна.
"""
from __future__ import annotations
import hmac
import json
import threading

NAME, ROLES = "chat_allow", "chat_role"
SAFE_MODES = ("manual", "plan")      # у цих режимах агент питає про кожну зміну; без режиму CLI взяв би його з налаштувань користувача
CHANGED = ("Сталі дозволи розмов не підтверджено печаткою Mozok: жоден із них не діє, агенти знову питають про кожну дію. "
           "Потрібні дайте заново, коли агент спитає")
ROLE_CHANGED = "Роль розмови не підтверджено печаткою Mozok, тож агент у ній не запускається, доки ви її не підтвердите: "
SEALED = "Сталі дозволи розмов запечатано: зміни не через Mozok тепер буде видно"


def payload(rows) -> bytes:
    """Що запечатано: дозволи розмови разом із текою й роллю, для яких їх дали, і режим, у якому питають не про все."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            loose = r.get("mode") not in SAFE_MODES
            if r.get("allow") or r.get("allow_until") or loose or "role" in r:
                out.append([r.get("id"), r.get("cwd"), r.get("allow") or [], r.get("allow_until") or {}, [r.get("mode")] if loose else None, r.get("role")])
    return json.dumps(sorted((json.dumps(x, ensure_ascii=True, sort_keys=True) for x in out))).encode("ascii")


def _role(r: dict) -> bytes:
    return json.dumps([r.get("id"), "role" in r, r.get("role")], ensure_ascii=True, sort_keys=True).encode("ascii")


class ChatSeal:
    def __init__(self, log, seal=None):
        self.log, self.seal = log, seal                   # seal.Seal; None — тести й інструменти без печатки
        self.notes: list[tuple[str, bool, str]] = []      # рядки журналу; забирає ядро
        self.tell = None                                  # журнал, коли ядро вже працює: (дія, ок, текст)
        self.lock = threading.RLock()                     # звірка, правка дозволів і запис файла не перемежовуються
        self.stop: set[str] = set()                       # розмови, чий процес запущено з непідтвердженим режимом чи роллю
        self.dropped = False                              # щось прибрано або вперше запечатується: файл треба переписати
        self._sealed: bytes | None = None                 # останній вміст, відомий сховищу
        self._unchecked: bytes | None = None              # сховище на старті мовчало: цей вміст ще звіримо
        self._next: bytes | None = None                   # те, що саме записується
        self._first = False                               # файл із версії без печатки ще не переписано
        self._doubt: set = set()                          # … і ролі саме цих розмов

    def loaded(self, rows) -> None:
        """Розмови щойно прочитано з файла (порожній перелік — файла немає)."""
        if not isinstance(rows, list):
            return
        seen: set = set()                                 # другий рядок із тим самим номером підмінив би першого
        rows[:] = [r for r in rows if isinstance(r, dict) and not (str(r.get("id")) in seen or seen.add(str(r.get("id"))))]
        if self.seal is None:
            return
        was = payload(rows)
        st = self.seal.check(NAME, was)
        if st == "off":
            self._unchecked, self._doubt = was, {r.get("id") for r in rows}
            return
        self._judge(st, was, rows, rows)
        if not rows and st == "bad":                      # файл стерто: давня його копія дозволів уже не поверне
            self._stamp(was)

    def verify(self, metas) -> None:
        """Сховище мовчало на старті: щойно воно озветься, звірити прочитане — раніше, ніж дозвіл спрацює чи його запечатають."""
        if self._unchecked is None:
            return
        with self.lock:
            if self._unchecked is None:
                return
            st = self.seal.check(NAME, self._unchecked)
            if st != "off":
                was, self._unchecked = self._unchecked, None
                if self._judge(st, was, metas, [r for r in metas if r.get("id") in self._doubt]):
                    self._doubt = set()

    def _judge(self, st: str, was: bytes, rows: list, old: list) -> bool:
        """rows — усі розмови, old — ті з них, що прочитано з файла. False — сховище змовкло на півдорозі: звіримо іншим разом."""
        if st == "new":                                   # файл ще з версії без печатки (або його немає): приймаємо один раз
            for r in old:
                r.pop("sig", None)
            if not old:
                self._stamp(was)
            self._first = self.dropped = bool(old)        # відбиток ляже після файла з підписами: зірветься — приймемо ще раз
            if was != payload([]):
                self._say("chat.allow.seal", True, SEALED)
            return True
        if not self._roles(old):
            self._unchecked, self._doubt = was, {r.get("id") for r in old}
            return False
        if st == "bad":
            self._refuse(rows)
        else:
            self._sealed = was
        return True

    def _roles(self, rows: list) -> bool:
        want = self.seal.sign(ROLES, [_role(r) for r in rows], make=False)
        if want is None:
            return False
        if not want:                                      # запис сховища зіпсовано: звіряти нема з чим, підпишемо наново
            for r in rows:
                r.pop("sig", None)
            return True
        for r, sig in zip(rows, want):
            if r.get("unsure") or not (isinstance(r.get("sig"), str) and hmac.compare_digest(r["sig"].encode("utf-8", "replace"), sig.encode("ascii"))):
                r.pop("sig", None)
                self.stop.add(r.get("id"))
                self.dropped = True
                if r.get("unsure"):                       # про неї вже сказано
                    continue
                r["unsure"] = True
                self._say("chat.role.unsigned", False, ROLE_CHANGED + f"«{str(r.get('title') or '')[:60]}»")
        return True

    def silent(self) -> bool:
        """Прочитане з файла ще не звірено: сховище мовчить."""
        return self._unchecked is not None

    def sign(self, metas) -> None:
        """Підписати ролі розмов; сховище мовчить — іншим разом. Разом із новою підписуємо всі: у сховищі міг з'явитись новий ключ."""
        if self.seal is None:
            return
        sure = [m for m in metas if not m.get("unsure") and m.get("id") not in self._doubt]
        if all("sig" in m for m in sure) and (self._unchecked is not None or payload(metas) == self._sealed):
            return
        for m, sig in zip(sure, self.seal.sign(ROLES, [_role(m) for m in sure]) or []):
            m["sig"] = sig

    def saving(self, rows) -> bytes | None:
        """Розмови зараз запишуться у файл саме такими. Повертає попередній відбитий вміст — для back()."""
        if self.seal is None or self._unchecked is not None:      # неперевіреного не запечатуємо
            return None
        if self.notes and self.tell is not None:          # минулого разу журнал не прийняв
            late, self.notes = self.notes, []
            for row in late:
                self._say(*row)
        was, now = self._sealed, payload(rows)
        self._next = now
        if now != was and not self._first:
            self._stamp(now)
        return was

    def back(self, was: bytes | None) -> None:
        """Файл не записався: у сховищі знову має бути відбиток того, що лежить на диску."""
        if was is not None and was != self._sealed:
            self._stamp(was)

    def kept(self) -> None:
        """Файл записано."""
        if self._first and self._next is not None:
            self._stamp(self._next)
        self.dropped = self._first = False

    def _stamp(self, now: bytes) -> None:
        try:
            self._sealed = now if self.seal.stamp(NAME, now) else None
        except OSError as e:
            self._sealed = None                           # наступний запис спробує ще раз
            self.log.warning("розмови: дозволи не запечатано (%s)", e)

    def _refuse(self, rows) -> None:
        """Прибрати з розмов усе, що діє без запиту, і сказати про це — навіть коли прибирати нема чого: файл однаково чужий."""
        for r in rows:
            if r.get("mode") not in SAFE_MODES:
                r["mode"] = "manual"
                self.stop.add(r.get("id"))
            r["allow"], r["allow_until"] = [], {}
        self.dropped = True
        self.log.error("розмови: сталі дозволи не підтверджено печаткою — жоден із них не діє")
        self._say("chat.allow.unsigned", False, CHANGED)

    def _say(self, *row) -> None:
        try:
            if self.tell is not None:
                return self.tell(*row)
        except Exception as e:                            # noqa: BLE001 — журнал зайнятий: ні запис, ні запит через нього не падають
            self.log.warning("розмови: рядок журналу відкладено: %r", e)
        self.notes.append(row)
