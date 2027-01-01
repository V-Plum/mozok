"""Сталі дозволи агентів (AH-168): дії, які агенти виконують без запиту власникові.

Лежать у `state/approval_rules.json`; відбиток файла — у сховищі паролів (seal.py, AH-287).
"""
from __future__ import annotations
import json
import pathlib
import threading
import time

from . import paths
from .file_seal import REDO, FileSeal
from .gateway_error import GatewayError

_RULES = paths.STATE / "approval_rules.json"
MAX_RULES = 100
MAX_RULE_MINUTES = 24 * 60     # довший «тимчасовий» дозвіл — це вже сталий: його дають свідомо
SEAL_RULES = "approval_rules"
RULES_CHANGED = ("Сталі дозволи агентів змінено не через Mozok: жоден із них не діє, агенти знову питають про кожну дію. "
                 "Потрібні дозволи дайте заново, коли агент попросить")
RULES_SEALED = "Сталі дозволи агентів запечатано: зміни не через Mozok тепер буде видно"


class Rules:
    """Сталі дозволи (AH-168): дія, яку агенти виконують без запиту. Прив'язані до дії, не до агента."""

    def __init__(self, path: pathlib.Path = _RULES, now=time.time, seal=None):
        self.path, self._now = path, now
        self._lock = threading.RLock()
        self.seal = FileSeal(seal, SEAL_RULES)      # seal.Seal або None (тести без печатки)
        self.changed = False                # файл змінено чи стерто не через Mozok: жоден дозвіл із нього не діє (AH-287)
        self._just = False                  # це з'ясувалось щойно, посеред зміни: та сама зміна позначки не знімає
        self.notes: list[tuple[str, bool, str]] = []      # рядки журналу; забирає AgentGateway
        self.tell = None                    # журнал, коли ядро вже працює: (дія, ок, текст)
        raw, there = None, True
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            there = False
        except (OSError, ValueError):
            pass
        listed = raw if isinstance(raw, list) else []
        # Запис із незрозумілим терміном не стає сталим дозволом — він просто не діє.
        self._items: list[dict] = [r for r in listed if isinstance(r, dict) and r.get("key") and isinstance(r["key"], str) and ("until" not in r or self._timed(r["until"]))]
        self._file = {r["key"] for r in self._items}      # що прийшло з файла, а не від власника за цей запуск
        self._was = self._payload(listed)
        self._disk: bytes | None = None     # вміст, який лежить на диску й відомий сховищу; None — змінено не через Mozok або печатки немає
        if seal is None:
            return
        # Сталий дозвіл, дописаний у файл не через Mozok, — це дія агента без запиту власникові. Печатка (seal.py)
        # лежить лише в сховищі паролів: вигляд файла той самий, що й раніше. Відсутній файл і порожній — одне й те
        # саме, і перший запуск із печаткою запечатує й «порожньо»: файл, якого не було, не з'явиться «як зі старої версії».
        was, seal = self._was, self.seal
        st = seal.check(was)
        if st == "bad" or (st == "ok" and there and not isinstance(raw, list)):
            self.changed, self._items = True, []
            self.notes.append(("mcp.rules.unsigned", False, RULES_CHANGED))
            return
        if st == "ok":
            self._disk = was
        try:
            if st == "new" and not there:
                if seal.stamp(was):
                    self._disk = was
            elif there and (st == "new" or (st == "ok" and listed != self._items)):      # файл із версії без печатки або з непридатними рядками: запечатуємо те, що діє
                if st == "new":             # спершу печатка на те, що лежить: невдалий запис нижче поверне сховищу саме її
                    if not seal.stamp(was):
                        return
                    self._disk = was
                if listed != self._items:
                    self._save()
                if st == "new" and self._disk is not None:
                    self.notes.append(("mcp.rules.seal", True, RULES_SEALED))
        except OSError:
            pass

    def _say(self, *row) -> None:
        if self.tell is None:
            self.notes.append(row)
        else:
            self.tell(*row)

    def _verify(self, force: bool = False) -> None:
        """Сховище мовчало на старті (AH-332): щойно воно відповість, звірити прочитане. Force — перед кожною зміною дозволів."""
        if force:
            self._just = False
        st = self.seal.again(force)
        if st is None:
            return
        if st == "bad":                     # спершу забрати дозволи й сказати, а вже тоді писати на диск: він може й відмовити
            self._items = [r for r in self._items if r["key"] not in self._file]
            self.changed = self._just = True
            self._say("mcp.rules.unsigned", False, RULES_CHANGED)
        try:
            if st == "bad":
                if self._items:             # дозволи, які власник дав уже за цей запуск, лишаються
                    self._save(False)
            elif st == REDO:
                self._save(False)
            elif st == "new":
                if self.path.exists():
                    self._save(False)
                elif self.seal.stamp(self._was):
                    self._disk = self._was
                if self._file:
                    self._say("mcp.rules.seal", True, RULES_SEALED)
            elif self._payload(self._items) == self._was:
                self._disk = self._was
            else:                           # поки сховище мовчало, дозволи змінювали: на диску вже нове, без печатки
                self._save(False)
        except OSError:                     # сховище чи диск знову підвели
            self.seal.owe()

    @staticmethod
    def _payload(items) -> bytes:
        return json.dumps(items, ensure_ascii=False, sort_keys=True).encode("utf-8")

    def _save(self, owner: bool = True) -> None:
        """owner — дозволи змінив власник, а не саме ядро. Відбиток у сховище, потім файл. Сховище щойно зникло (SealDown, це OSError) — нічого не записано. Файл не
        записався — сховищу повертаємо відбиток того, що Mozok записав востаннє, а не того, що зараз лежить на диску:
        інакше підмінений файл, який не дає себе переписати, отримав би печатку від самого ядра."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = self._payload(self._items)
        mac = self.seal.stamp(payload)
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            if mac and self._disk is not None:
                try:
                    self.seal.stamp(self._disk)
                except OSError:
                    pass
            raise
        self._disk = payload if mac else None
        if owner and not self._just:
            self.changed = False            # власник щойно сам змінив дозволи: файл знову з печаткою

    def accept(self) -> None:
        """Власник прочитав «змінено не через Mozok» і лишає те, що діє зараз (зі зміненого файла не взято нічого)."""
        with self._lock:
            self._verify(True)
            self._save()

    @staticmethod
    def _timed(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0

    def _sweep(self) -> None:
        """Тимчасовий дозвіл (AH-240) зникає сам, щойно сплив його термін. Термін, довший за найбільший можливий, —
        ознака переведеного назад годинника: такий дозвіл теж не діє."""
        now = self._now()
        live = [r for r in self._items if "until" not in r or now < r["until"] <= now + MAX_RULE_MINUTES * 60 + 60]
        if len(live) != len(self._items):
            self._items = live
            try:
                self._save(False)
            except OSError:               # у пам'яті вже вужче, ніж на диску; запишеться з наступною зміною
                pass

    def has(self, key: str, errand: bool = False) -> bool:
        """errand — питає розмова доручення (AH-244): їй досить лише дозволу, який власник окремо позначив для доручень."""
        with self._lock:
            self._verify()
            self._sweep()
            return any(r["key"] == key and (not errand or r.get("errands") is True) for r in self._items)

    def set_errands(self, key: str, on: bool) -> dict:
        """Чи діє цей дозвіл і в дорученнях, які агент виконує без власника. Позначає той, хто може давати сталі
        дозволи: власник у вікні або пристрій із повним доступом."""
        with self._lock:
            self._verify(True)
            self._sweep()
            for r in self._items:
                if r["key"] == key:
                    was = r.get("errands") is True
                    if on:
                        r["errands"] = True
                    else:
                        r.pop("errands", None)
                    try:
                        self._save()
                    except OSError:       # не записалось — не діє: у пам'яті не має лишитись ширший дозвіл, ніж на диску
                        r.pop("errands", None)
                        if was:
                            r["errands"] = True
                        raise
                    return dict(r)
        raise KeyError(key)

    def temporary(self, key: str) -> bool:
        with self._lock:
            return any(r["key"] == key and "until" in r for r in self._items)

    def list(self) -> list[dict]:
        with self._lock:
            self._verify()
            self._sweep()
            return [dict(r) for r in self._items]

    def add(self, rule: dict, by: str, minutes: int | None = None) -> dict:
        """`minutes` — тимчасовий дозвіл. Сталий важить більше: тимчасовим його не вкоротити; повторний тимчасовий
        лише подовжує термін. Повертає правило, яким воно стало."""
        with self._lock:
            self._verify(True)
            self._sweep()
            until = round(self._now() + minutes * 60) if minutes else None
            for r in self._items:
                if r["key"] == rule["key"]:
                    if "until" in r and (until is None or until > r["until"]):
                        # тимчасовий став сталим: позначку «і в дорученнях» давали на строк, сталому її ставлять окремо
                        keep = dict(r)
                        r.update(until=until, by=by) if until else (r.pop("until"), r.pop("errands", None), r.update(by=by))
                        try:
                            self._save()
                        except OSError:   # не записалось — не діє: у пам'яті не має лишитись ширший дозвіл, ніж на диску
                            r.clear()
                            r.update(keep)
                            raise
                    return dict(r)
            if len(self._items) >= MAX_RULES:
                raise GatewayError("Забагато сталих дозволів. Відкличте зайві в налаштуваннях.")
            self._items.append({"key": rule["key"], "title": rule["title"], "target": rule["target"],
                                "by": by, "created": self._now(), **({"until": until} if until else {})})
            try:
                self._save()
            except OSError:               # не записалось — не діє: дозвіл, якого немає на диску, зник би з перезапуском
                self._items.pop()
                raise
            return dict(self._items[-1])

    def remove(self, key: str) -> dict:
        with self._lock:
            self._verify(True)
            for r in self._items:
                if r["key"] == key:
                    at = self._items.index(r)
                    self._items.remove(r)
                    try:
                        self._save()
                    except OSError:       # не записалось — відкликання не відбулось: інакше дозвіл повернувся б із перезапуском
                        self._items.insert(at, r)
                        raise
                    return r
        raise KeyError(key)
