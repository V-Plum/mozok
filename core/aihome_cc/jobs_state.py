"""Файл стану завдань state/jobs.json (AH-311): паузи, хто веде завдання, останні запуски.

Зіпсований файл — не порожній: чиєсь «на паузі» з нього мовчки не зникає. Поруч лежить копія (jobs.last.json): її
пишемо, щойно змінилась чиясь пауза чи закінчилось завдання, що йде за годинником, а решту змін — не частіше ніж раз на
годину. Основний зник чи зіпсувався — беремо копію; немає й копії — завдання стають на паузу, доки людина їх не перегляне.
Сам зіпсований файл зберігаємо як jobs.broken-<час>.json."""
from __future__ import annotations
import json
import os
import pathlib
import time

from .actions import when

KEEP_EVERY = 3600
BROKEN_KEEP = 5
RESTORED = "Файл стану завдань зник або був зіпсований: узято його останню копію, паузи на місці."
LOST = "Файл стану завдань зіпсований, а копії немає. Завдання й служби ядра поставлено на паузу: перегляньте їх і зніміть паузу з потрібних."


def write(path: pathlib.Path, text: str) -> None:
    """Цілком або ніяк: обірваний запис не має стерти паузи й позначки (AH-260)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    for n in range(6):                   # Windows: файл на мить тримає антивірус чи той, хто його саме читає
        try:
            return tmp.replace(path) and None
        except PermissionError:
            if n == 5:
                raise
            time.sleep(0.05)


def _read(path: pathlib.Path) -> dict | None:
    """None — зіпсований; FileNotFoundError і решта OSError — нагору."""
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        return None
    return st if isinstance(st, dict) and all(isinstance(v, dict) for v in st.values()) else None


def last(path: pathlib.Path) -> pathlib.Path:
    return path.with_name(path.stem + ".last.json")


def read(path: pathlib.Path) -> tuple[dict, str | None]:
    """(стан, None | RESTORED | LOST). OSError — зараз не прочитати: сам файл чи копію."""
    there = True
    try:
        st = _read(path)
    except FileNotFoundError:
        st, there = None, False
    if st is not None:
        return st, None
    try:
        st = _read(last(path))
    except FileNotFoundError:
        if not there:                            # нове місце
            return {}, None
    if there:
        _set_aside(path)
    return (st, RESTORED) if st is not None else ({}, LOST)


def _set_aside(path: pathlib.Path) -> None:
    """Для розбору. Не вийшло — паузи важливіші: через це не чекаємо."""
    new = path.with_name(f"{path.stem}.broken-{time.strftime('%Y%m%d-%H%M%S')}.json")
    tmp = new.with_suffix(".tmp")
    try:
        raw = path.read_bytes()
        old = sorted(path.parent.glob(path.stem + ".broken-*.json"))
        if any(f.read_bytes() == raw for f in old):      # той самий: ядро вже бачило його минулого старту
            return
        tmp.write_bytes(raw)
        tmp.replace(new)
        for f in old[:-(BROKEN_KEEP - 1)]:
            f.unlink()
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


class Copy:
    """Копія поруч: пишеться рідко, бо стан міняється щохвилини, а паузи — ні."""

    def __init__(self, path: pathlib.Path, now=time.time):
        self.path, self._now, self._what, self._at = last(path), now, None, 0.0

    def stale(self) -> None:
        """Наступний запис стану оновить і копію."""
        self._what = None

    def keep(self, st: dict) -> None:
        what = {j: (bool(v.get("paused")), v.get("mode"), bool(v.get("lost"))) for j, v in st.items()}
        what = {j: w for j, w in what.items() if w != (False, None, False)}
        if what == self._what and 0 <= self._now() - self._at < KEEP_EVERY:
            return
        # «виконується зараз» — лише про цю мить: у копії воно стало б звітом про збій, якого не було
        write(self.path, json.dumps({j: {k: x for k, x in v.items() if k not in ("running_since", "child", "catching")} for j, v in st.items()}, ensure_ascii=False))
        self._what, self._at = what, self._now()


def tell(facade, log) -> None:
    """Що сталося зі станом завдань — у журнал: на старті або щойно файл прочитався."""
    for ok, text in facade.jobs.told():
        try:
            facade.journal.add("ядро", "jobs.state", ok, text)
        except Exception as e:                       # noqa: BLE001 — журнал не має зупинити ні старт, ні завдання
            log.warning("завдання: запис про файл стану не потрапив у журнал: %r (%s)", e, text)
    for j in facade.jobs.interrupted():              # завдання, які застав минулий збій ядра (AH-260)
        try:
            at = when(j["started"])
            facade.journal.add("ядро", "jobs.interrupted", None, f"Завдання «{j['title']}»" + (f" (розпочато о {at})" if at else "")
                               + ": ядро перезапустилось під час запуску — невідомо, чи воно завершилось. Перевірте журнал завдання.")
        except Exception as e:                       # noqa: BLE001
            log.warning("завдання: запис про перерваний запуск не потрапив у журнал: %r", e)
