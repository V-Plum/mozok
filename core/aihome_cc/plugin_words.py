"""Слова описових перевірок двома мовами (AH-189): текст складається за `message`, переклад — за його парою в `en`.

Перекладач отримує готову пару «цей текст → цей переклад» і впізнає лише точний збіг. Шаблонів сюди не давати: вони чіпляли б
чужі тексти, зокрема те, що людина схвалює в запиті агента.

Пам'ять (`SAID`) тримає все, що перевірки кажуть щопроходу, зокрема з мінливими числами. На диск (`KEPT`, AH-330) ідуть лише тексти,
з якими проблема вийшла в сповіщення: саме вони лишаються в інцидентах і журналі й мають перекладатись і після перезапуску."""
from __future__ import annotations
import json
import pathlib
import threading

from . import i18n, paths, safe_json
from .events import Alert, NEW
from .incidents import MAX_TEXT

KEEP = 2000                                # пар у пам'яті й на диску: найдавніші відпадають
FILE = paths.STATE / "plugin_words.json"


def _put(d: dict, text: str, english: str) -> None:
    d.pop(text, None)
    d[text] = english
    while len(d) > KEEP:
        d.pop(next(iter(d)), None)


def remember(text: str, english: str | None) -> None:
    if english and english != text:
        _put(i18n.SAID, text, english)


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


class Kept:
    """Пари, що лежать на диску. Підписник шини алертів — першим: далі ті самі тексти бере облік інцидентів."""

    def __init__(self, log, path: pathlib.Path = FILE):
        self.log, self.path = log, path
        self._lock = threading.Lock()
        self._owed = False                     # минулий запис не вдався: дописати з наступним
        i18n.KEPT.clear()
        try:
            raw = safe_json.loads(path.read_text(encoding="utf-8"))
            i18n.KEPT.update([(k, v) for k, v in raw.items() if isinstance(v, str) and v][-KEEP:])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:      # це лише переклади: почнемо з порожнього
            log.warning("слова плагінів: файл не читається (%s)", type(e).__name__)

    def heard(self, alert: Alert) -> None:
        text = str(alert.message)
        english = i18n.SAID.get(text)
        with self._lock:
            new = self._owed
            for t, e in {text: english, text[:MAX_TEXT]: english and english[:MAX_TEXT]}.items():      # інцидент довгий текст обрізає
                if e and i18n.KEPT.get(t) != e:
                    _put(i18n.KEPT, t, e)
                    new = True
                elif not e and alert.kind == NEW and i18n.KEPT.pop(t, None):      # перевірка щойно сказала це вже без перекладу: автор його прибрав
                    new = True
            if new:
                self._write()

    def _write(self) -> None:
        self._owed = True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(i18n.KEPT), encoding="ascii")
            tmp.replace(self.path)
            self._owed = False
        except OSError as e:
            self.log.warning("слова плагінів не записано: %s", type(e).__name__)
