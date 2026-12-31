"""Демо-режим Mozok (AH-271): справжнє ядро на вигаданому домі.

    python core/tools/demo.py [--port 8797] [--lang en] [--data ТЕКА] [--keep]

Запускає заступника Home Assistant (demo_home.py) і окреме ядро Mozok на іншому порту з одноразовою текою
даних. Ядро те саме, що й у справжній установці; вигадане лише те, що воно читає. Навіщо: спробувати Mozok без
Home Assistant, робити знімки екрана без чужих назв і ганяти перевірки інтерфейсу на сталих даних.

Чого демо-ядро не чіпає:
  • справжні дані Mozok — тека даних своя (одноразова), порт свій;
  • сховище паролів Windows — у процесі демо-ядра його замінено сховищем у пам'яті, тож ні токен справжнього
    Telegram-бота, ні паролі роутерів, ні печатка файлів стану сюди не потраплять і звідси не запишуться;
  • агентів — їх вимкнено (agents.enabled: false): ядро відхиляє запити, що запускали б Claude Code чи хост
    терміналів, сторінки «Агенти» у вікні немає;
  • Home Assistant — тут він лише заступник на 127.0.0.1.

Що лишається справжнім: це той самий комп'ютер. Вартовий перевіряє інтернет і місце на диску, сторінка копій
працює по-справжньому (копіює туди, куди їй скажуть), кроки майстра читають стан Windows.

Вікно до демо-ядра під'єднується адресою з параметром ?core=…&token=… (її друкує цей скрипт).
"""
from __future__ import annotations
import argparse
import asyncio
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
CORE = HERE.parent
sys.path.insert(0, str(HERE))


def memory_keyring() -> None:
    """Сховище паролів лише в пам'яті цього процесу — замість сховища Windows, усіма шляхами, якими ядро до нього ходить."""
    import keyring
    import keyring.backend

    class Memory(keyring.backend.KeyringBackend):
        priority = 1
        store: dict = {}

        def get_password(self, service, username):
            return self.store.get((service, username))

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    keyring.set_keyring(Memory())
    try:                                  # печатка файлів стану бере сховище Windows напряму
        import keyring.backends.Windows as win
        win.WinVaultKeyring = Memory
    except Exception:                     # noqa: BLE001 — не Windows
        pass


MARK = "demo.marker"


def refusal(data: pathlib.Path) -> str | None:
    """Чому з цією текою даних демо-ядро запускати не можна. None — можна."""
    import yaml
    if not data.is_absolute():
        return "тека даних має бути повним шляхом"
    if not (data / MARK).is_file():
        return "це не тека демо (немає позначки)"
    try:
        cfg = yaml.safe_load((data / "config.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return "у теці немає налаштувань демо"
    http, agents = cfg.get("http") or {}, cfg.get("agents") or {}
    if http.get("host") != "127.0.0.1" or http.get("port") in (None, 8787, 8788, 8791):
        return "порт демо-ядра не заданий або збігається зі справжнім Mozok"
    if agents.get("enabled") is not False or agents.get("host_port") in (None, 8791):
        return "агентів у демо не вимкнено"
    return None


def run_core() -> None:
    """Усередині процесу демо-ядра: спершу сховище в пам'яті, потім звичайний запуск."""
    if not os.environ.get("MOZOK_DEMO"):
        raise SystemExit("Це внутрішній режим demo.py.")
    why = refusal(pathlib.Path(os.environ.get("MOZOK_DATA") or ""))
    if why:
        raise SystemExit(f"Демо-ядро не запущено: {why}.")
    memory_keyring()
    sys.path.insert(0, str(CORE))
    from aihome_cc.__main__ import main
    main([])


def config_text(port: int) -> str:
    return f"""# Демо-режим Mozok: одноразова тека, вигаданий дім.
http:
  enabled: true
  host: 127.0.0.1
  port: {port}
agents:
  enabled: false
  host_port: {port + 2}
engines:
  watchdog:
    enabled: true
    interval_sec: 120
    notify: false
  collector:
    enabled: false
mqtt:
  enabled: false
vitals:
  weather: weather.home
  power:
    load: sensor.power_now
    solar: sensor.solar_power
    battery_soc: sensor.battery_level
"""


def child_env(data: pathlib.Path, home_port: int) -> dict:
    import demo_home
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MOZOK_", "CC_", "HA_")) and k != "AIHOME_HA_CREDENTIALS"}
    env.update(MOZOK_DATA=str(data), MOZOK_HOUSE="", MOZOK_DEMO="1", HA_URL=f"http://127.0.0.1:{home_port}", HA_TOKEN=demo_home.TOKEN, PYTHONUTF8="1")
    return env


def wait_health(port: int, seconds: float = 60, proc=None) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if proc is not None and proc.poll() is not None:
            return False                  # наше ядро вже завершилось: відповідає хтось інший або ніхто
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as f:
                if b"mozok" in f.read():
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def busy(port: int) -> bool:
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def start(port: int = 8797, lang: str = "uk", data: pathlib.Path | None = None, seed=None):
    """Запускає заступника й ядро. Повертає (процес ядра, функція зупинки, тека даних, токен)."""
    import demo_home
    home_port = port + 1
    if not 1024 < port < 65530 or set(range(port, port + 3)) & set(range(8787, 8792)):
        raise SystemExit("Порти 8787–8791 належать справжньому Mozok: оберіть інший --port (демо займає три порти поспіль).")
    data = pathlib.Path(data).resolve() if data else pathlib.Path(tempfile.mkdtemp(prefix="mozok-demo-"))
    # Лише порожня тека або тека попереднього демо: чужі дані демо не перезаписує.
    if data.exists() and any(data.iterdir()) and not (data / MARK).is_file():
        raise SystemExit(f"Тека {data} не порожня й не є текою демо.")
    for p in (port, home_port, port + 2):
        if busy(p):
            raise SystemExit(f"Порт {p} уже зайнятий: оберіть інший (--port).")
    (data / "state").mkdir(parents=True, exist_ok=True)
    (data / MARK).write_text("Mozok demo data: safe to delete.\n", encoding="utf-8")
    (data / "config.yaml").write_text(config_text(port), encoding="utf-8")
    if seed:
        seed(data, lang)
    server = demo_home.serve(home_port, lang)
    threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True).start()
    proc = subprocess.Popen([sys.executable, "-X", "utf8", str(pathlib.Path(__file__).resolve()), "--core"], cwd=str(data), env=child_env(data, home_port))

    def stop():
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/shutdown", data=b'{"deliberate": true}', method="POST",
                                         headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).read()
            proc.wait(15)
        except Exception:                 # noqa: BLE001
            pass
        if proc.poll() is None:
            proc.kill()
        server.should_exit = True

    def token() -> str:
        try:
            return (data / "state" / "api_token").read_text(encoding="ascii").strip()
        except OSError:
            return ""

    if not wait_health(port, proc=proc):
        stop()
        raise SystemExit(f"Демо-ядро не відповіло на порту {port}. Журнал: {data / 'logs'}")
    return proc, stop, data, token()


def main() -> None:
    ap = argparse.ArgumentParser(description="Mozok demo: a real core on a made-up home.")
    ap.add_argument("--core", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--port", type=int, default=8797, help="port of the demo core; the made-up home takes the next one")
    ap.add_argument("--lang", choices=("uk", "en"), default="uk")
    ap.add_argument("--data", help="data folder (default: a new temporary one)")
    ap.add_argument("--keep", action="store_true", help="do not delete the temporary data folder on exit")
    args = ap.parse_args()
    if args.core:
        return run_core()
    import demo_seed
    proc, stop, data, token = start(args.port, args.lang, args.data, demo_seed.seed)
    print(f"Mozok demo core: http://127.0.0.1:{args.port}   data: {data}")
    print(f"Window address:  ?core=http://127.0.0.1:{args.port}&token={token}")
    print("Ctrl+C to stop.")
    try:
        while proc.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop()
        if not args.data and not args.keep:
            shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    main()
