"""Слова описових перевірок двома мовами (AH-189): текст складається за `message`, переклад — за його парою в `en`.

Перекладач отримує готову пару «цей текст → цей переклад» і впізнає лише точний збіг. Шаблонів сюди не давати: вони чіпляли б
чужі тексти, зокрема те, що людина схвалює в запиті агента.

Самі пари лежать і на диску (AH-330): рядок журналу чи інциденту, зроблений до перезапуску, після нього теж перекладається."""
from __future__ import annotations
import json
import os
import pathlib
import threading

from . import i18n, paths

KEEP = 2000                                # пар у пам'яті: найдавніші відпадають
FILE = paths.STATE / "plugin_words.json"
DELAY = 30.0                               # нові пари пишемо разом, а не файл на кожну, с
_lock = threading.Lock()
_path: pathlib.Path | None = None          # None — load не кликали: на диск не пишемо
_timer: threading.Timer | None = None
_log = None


def load(log, path: pathlib.Path = FILE) -> None:
    global _path, _log
    flush()
    _path, _log = path, log
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        pairs = [(k, v) for k, v in raw.items() if isinstance(v, str) and v][-KEEP:]
    except FileNotFoundError:
        return
    except (OSError, ValueError, AttributeError) as e:      # зіпсований файл — лише переклади: почнемо з порожнього
        log.warning("слова плагінів: файл не читається (%s)", type(e).__name__)
        return
    with _lock:
        for k, v in pairs:
            i18n.SAID.setdefault(k, v)


def flush() -> None:
    """Дописати на диск те, що чекає. Кличуть таймер і зупинка ядра."""
    global _timer
    with _lock:
        if _timer is None or _path is None:
            return
        _timer.cancel()
        _timer = None
        try:
            _path.parent.mkdir(parents=True, exist_ok=True)
            tmp = _path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(i18n.SAID, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(_path)
        except OSError as e:
            _log.warning("слова плагінів не записано: %s", type(e).__name__)


def remember(text: str, english: str | None) -> None:
    global _timer
    if not english or english == text:
        return
    with _lock:
        new = i18n.SAID.pop(text, None) != english
        i18n.SAID[text] = english
        while len(i18n.SAID) > KEEP:
            i18n.SAID.pop(next(iter(i18n.SAID)), None)
        if new and _path is not None and _timer is None:
            _timer = threading.Timer(DELAY, flush)
            _timer.daemon = True
            _timer.start()


def say(c: dict, slots: dict, default: str) -> tuple[str, str | None]:
    """Готовий текст і його переклад. c["message_en"] ставить завантажувач плагіна."""
    def put(t: str) -> str:
        for k, x in slots.items():
            t = t.replace("{" + k + "}", str(x))
        return t
    text = put(str(c.get("message") or default))
    english = put(str(c["message_en"])) if c.get("message") and c.get("message_en") else None
    remember(text, english)
    return text, english
