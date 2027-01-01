"""Демо для кнопки «Спробувати без Home Assistant» (AH-299): запускає його ядро Mozok (aihome_cc/demo_try.py).

    python core/tools/demo_button.py [uk|en]

Перший рядок виводу — JSON: {"url": …} або {"error": "ports" | "page" | "start", "why": …}. Працює, доки відкрито stdin або доки
демо не завершили в ньому самому; тоді зупиняє демо-ядро й прибирає теку.
"""
from __future__ import annotations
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

PREFIX = "mozok-demo-try-"
PORTS = range(8797, 8857, 10)          # кожне демо займає три порти поспіль


def free_port() -> int | None:
    return next((p for p in PORTS if not any(demo.busy(p + i) for i in range(3))), None)


def sweep(root: pathlib.Path, now: float, age: float = 86400) -> None:
    """Теки демо, які закрили разом із комп'ютером чи вбили: старші за добу й лише з нашою позначкою."""
    for p in root.glob(PREFIX + "*"):
        try:
            if now - (p / demo.MARK).stat().st_mtime > age:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def say(**kw) -> None:
    print(json.dumps(kw), flush=True)


def main() -> None:
    lang = "en" if sys.argv[1:] == ["en"] else "uk"
    gone, ready = threading.Event(), threading.Event()

    def wait():
        try:
            while os.read(0, 1024):
                pass
        except OSError:
            pass
        gone.set()
        if not ready.is_set():
            os._exit(0)                 # ще запускається: ядро побачить закритий stdin і завершиться саме
    threading.Thread(target=wait, daemon=True).start()
    root = pathlib.Path(tempfile.gettempdir())
    sweep(root, time.time())
    port = free_port()
    if demo_page.web_dir() is None:
        return say(error="page")
    if port is None:
        return say(error="ports")
    data = pathlib.Path(tempfile.mkdtemp(prefix=PREFIX))
    try:
        try:
            proc, stop, _data, token = demo.start(port, lang, data, demo_seed.seed, agent=True, quiet=True)
        except (SystemExit, Exception) as e:      # noqa: BLE001 — причину запише в журнал ядро, що нас запустило
            return say(error="start", why=repr(e)[:500])
        ready.set()
        try:
            say(url=demo_page.address(port, token))
            while proc.poll() is None and not gone.wait(0.5):
                pass
        finally:
            stop()
    finally:
        shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    main()
