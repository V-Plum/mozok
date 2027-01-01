"""Демо для кнопки «Спробувати без Home Assistant» (AH-299): запускає його ядро Mozok (aihome_cc/demo_try.py).

    python core/tools/demo_button.py [uk|en]

Перший рядок виводу — JSON: {"url": …} або {"error": "ports" | "page" | "start", "why": …}. Працює, доки відкрито stdin або доки
демо не завершили в ньому самому; тоді зупиняє демо-ядро й прибирає теку.
"""
from __future__ import annotations
import http.client
import itertools
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import demo                                                       # noqa: E402
import demo_page                                                  # noqa: E402
import demo_seed                                                  # noqa: E402
from aihome_cc import demo_try                                    # noqa: E402

PREFIX = demo_try.PREFIX
PORTS = range(8797, 8857, 10)          # кожне демо займає три порти поспіль
TRIES = 3


def free_ports():
    """По одному: перевірка кожного вільного порту у Windows — півсекунди."""
    return (p for p in PORTS if not any(demo.busy(p + i) for i in range(3)))


def reason(data: pathlib.Path, e: BaseException) -> str:
    """Чому не запустилось — з кінцем журналу демо-ядра: сама тека за мить зникне."""
    tail = []
    for p in sorted((data / "logs").glob("*.log")):
        try:
            tail += p.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
        except OSError:
            pass
    return "\n".join([repr(e)[:500], *tail])[:4000]


def say(**kw) -> None:
    print(json.dumps(kw), flush=True)


def launch(data: pathlib.Path, lang: str, gone: threading.Event):
    """(порт, процес, зупинка, токен). Не вийшло на одних портах — пробуємо наступні."""
    why = ""
    for port in itertools.islice(free_ports(), TRIES):
        if gone.is_set():
            return None
        try:
            proc, stop, _data, token = demo.start(port, lang, data, demo_seed.seed, agent=True, quiet=True)
            return port, proc, stop, token
        except (SystemExit, Exception) as e:      # noqa: BLE001 — причину запише в журнал ядро, що нас запустило
            why = reason(data, e)
    say(**({"error": "start", "why": why} if why else {"error": "ports"}))
    return None


def fill(port: int, token: str, data: pathlib.Path, lang: str) -> None:
    """Копії й розмови — коли сторінку вже відкрито: вони з'являються на ній самі."""
    try:
        demo_seed.chats(port, token, data, lang, waiting=False)      # запити агента закрили б новачкові пів сторінки ще до першого погляду
        demo_seed.warm(port, token, data, lang)
    except (OSError, ValueError, http.client.HTTPException):
        pass                            # демо закрили раніше, ніж воно наповнилось


def clear(data: pathlib.Path, seconds: float = 12) -> None:
    """Вигаданий агент чи копія, що саме йшла, відпускають теку за мить після ядра: Windows доти її не віддає."""
    end = time.time() + seconds
    while data.exists() and time.time() < end:
        shutil.rmtree(data, ignore_errors=True)
        time.sleep(0.2)


def main() -> None:
    lang, gone = "en" if sys.argv[1:] == ["en"] else "uk", threading.Event()

    def wait():
        try:
            while os.read(0, 1024):
                pass
        except OSError:
            pass
        gone.set()
    threading.Thread(target=wait, daemon=True).start()
    demo_try.sweep()
    if demo_page.web_dir() is None:
        return say(error="page")
    data = pathlib.Path(tempfile.mkdtemp(prefix=PREFIX))
    mark = data / demo.MARK
    mark.write_text("Mozok demo data: safe to delete.\n", encoding="utf-8")      # одразу: за нею прибирають покинуте
    try:
        got = launch(data, lang, gone)
        if got is None:
            return
        port, proc, stop, token = got
        try:
            if gone.is_set():
                return                    # скасували, поки запускалось
            say(url=demo_page.address(port, token, lang))
            filling = threading.Thread(target=fill, args=(port, token, data, lang), daemon=True)
            filling.start()
            ticks = 0
            while proc.poll() is None and not gone.wait(0.5):
                ticks += 1
                if ticks % 1200 == 0:     # демо живе: інше ядро не має прийняти його теку за покинуту
                    mark.touch()
        finally:
            stop()
        filling.join(5)                   # інакше він ще дописав би щось у прибрану теку
    finally:
        clear(data)


if __name__ == "__main__":
    main()
