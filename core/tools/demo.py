"""Демо-режим Mozok (AH-271): справжнє ядро на вигаданому домі.

    python core/tools/demo.py [--port 8797] [--lang en] [--data ТЕКА] [--keep]

Запускає заступника Home Assistant (demo_home.py) і окреме ядро Mozok на іншому порту з одноразовою текою
даних. Ядро те саме, що й у справжній установці; вигадане лише те, що воно читає. Навіщо: спробувати Mozok без
Home Assistant, робити знімки екрана без чужих назв і ганяти перевірки інтерфейсу на сталих даних.

Чого демо-ядро не чіпає:
  • справжні дані Mozok — тека даних своя (одноразова), порт свій;
  • сховище паролів Windows — у процесі демо-ядра його замінено сховищем у пам'яті, тож ні токен справжнього
    Telegram-бота, ні паролі роутерів, ні печатка файлів стану сюди не потраплять і звідси не запишуться;
  • агентів — їх вимкнено (хост терміналів не стартує, Claude Code не запускається);
  • мережу дому — Home Assistant тут лише заступник на 127.0.0.1.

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


def run_core() -> None:
    """Усередині процесу демо-ядра: спершу сховище в пам'яті, потім звичайний запуск."""
    if not os.environ.get("MOZOK_DEMO"):
        raise SystemExit("Це внутрішній режим demo.py.")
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


def wait_health(port: int, seconds: float = 60) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as f:
                if b"mozok" in f.read():
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def start(port: int = 8797, lang: str = "uk", data: pathlib.Path | None = None, seed=None):
    """Запускає заступника й ядро. Повертає (процес ядра, функція зупинки, тека даних, токен)."""
    import demo_home
    home_port = port + 1
    data = pathlib.Path(data) if data else pathlib.Path(tempfile.mkdtemp(prefix="mozok-demo-"))
    (data / "state").mkdir(parents=True, exist_ok=True)
    if not (data / "config.yaml").exists():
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

    if not wait_health(port):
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
