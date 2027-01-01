"""Демо-режим Mozok (AH-271): справжнє ядро на вигаданому домі.

    python core/tools/demo.py [--port 8797] [--lang en] [--data ТЕКА] [--keep]

Запускає заступника Home Assistant (demo_home.py) і окреме ядро Mozok на іншому порту з одноразовою текою
даних. Ядро те саме, що й у справжній установці; вигадане лише те, що воно читає. Навіщо: спробувати Mozok без
Home Assistant, робити знімки екрана без чужих назв і ганяти перевірки інтерфейсу на сталих даних.

Чого демо-ядро не чіпає:
  • справжні дані Mozok — тека даних своя (одноразова), порт свій;
  • сховище паролів Windows — у процесі демо-ядра його замінено сховищем у пам'яті, тож ні токен справжнього
    Telegram-бота, ні паролі роутерів, ні печатка файлів стану сюди не потраплять і звідси не запишуться;
  • агентів — справжніх тут немає (agents.enabled: false): ядро відхиляє запити, що запускали б Claude Code чи хост
    терміналів або читали їхні налаштування. Розмови працюють із вигаданим агентом (demo_agent.py):
    кілька готових відповідей, без моделі й без підписки; доручення — лише «Запустити зараз», не за розкладом. Зовсім без нього — --no-agent;
  • Home Assistant — тут він лише заступник на 127.0.0.1.

Що лишається справжнім: це той самий комп'ютер. Вартовий перевіряє інтернет і місце на диску, сторінка копій
працює по-справжньому, але лише всередині теки демо (demo_limits.py); доступу з мережі й бота Telegram немає. Майстер першого запуску бачить вигаданий комп'ютер.

Зібраний інтерфейс демо-ядро віддає саме (demo_page.py): адресу для браузера друкує цей скрипт. Вікно для розробки
під'єднується до нього параметрами ?core=…&token=…. Та сама річ кнопкою в застосунку — demo_button.py.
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


def stand_in_agent(data: pathlib.Path) -> None:
    """Замість Claude Code — вигаданий агент (demo_agent.py), до завантаження решти ядра. Відкриваються лише розмови й
    доручення; термінали, сервери MCP і кроки майстра, що чіпають справжній Claude Code, лишаються закритими."""
    from aihome_cc import agents
    home = str(data / "demo-home-files")
    agents.DEFAULT_CWD = home             # робоча тека розмов — вигадані файли, а не тека користувача
    agents._claude_exe = lambda: sys.executable
    from aihome_cc import chats, facade
    from aihome_cc.adapters import http_base

    class Registry(chats.ChatRegistry):
        def __init__(self, *a, **kw):
            kw.setdefault("spawn", self._stand_in)
            super().__init__(*a, **kw)

        def _stand_in(self, argv, cwd):
            script = str(HERE / "demo_agent.py")
            return self._spawn([sys.executable, "-X", "utf8", script, "--mcp-config", argv[argv.index("--mcp-config") + 1]], cwd)

    chats.ChatRegistry = Registry
    facade.ServiceFacade.agents_shown = True
    http_base.AGENT_WRITES = tuple(p for p in http_base.AGENT_WRITES if p not in ("/api/v1/chats", "/api/v1/memory", "/api/v1/errands", "/api/v1/board", "/api/v1/mentions"))


def made_up_machine(agent: bool) -> None:
    """Комп'ютер очима майстра першого запуску теж вигаданий: у демо він не питає справжній Claude Code, не читає
    антивірус і задачі Windows, а «Запуск разом із Windows» не переписує задачу справжнього Mozok."""
    import types
    from aihome_cc import onboarding, vmware

    class NoVmware(vmware.Vmware):
        folder = None                     # VMware «немає»: ні читати, ні перезапускати справжні машини нічим

        def list(self):
            return []

        def plan_create(self, folder):
            raise vmware.VmError("VMware на цьому комп'ютері немає")

    class Setup(onboarding.Onboarding):
        def __init__(self, facade, log, vm=None, run=None, path=onboarding.STATE):
            super().__init__(facade, log, vm=NoVmware(), run=self._nothing, path=path)
            self._disk = lambda _p: types.SimpleNamespace(free=int(212.4 * (1 << 30)))
            self._open = None             # «Сховище» й «Безпека Windows» справжнього комп'ютера не відкриваються
            self._with_windows = False

        @staticmethod
        def _nothing(*_a, **_kw):
            raise OSError("демо не запускає програм Windows")

        def _login(self):
            return {"installed": agent, "signed_in": agent, "plan": ""}

        def _codex(self):
            return {"installed": False, "signed_in": False, "checking": False, "note": ""}

        def _pf_ports(self):
            return {"state": "ok", "detail": "Працюють: ядро"}

        def _antivirus(self):
            return {"products": ["Windows Defender"], "realtime": True}

        def _task(self):
            return self._with_windows

        def do_autostart(self, p, actor):
            if not onboarding.WINDOWS:
                return super().do_autostart(p, actor)
            self._with_windows = True
            return "Mozok запускатиметься разом із Windows і повертатиметься після збою"

    onboarding.Onboarding = Setup


def end_with_launcher() -> None:
    """Запускач тримає наш stdin: щойно він зник (навіть якщо його вбили), демо-ядро теж завершується."""
    pipe = os.dup(0)                      # собі — копія, а stdin процесу порожній: дочірні програми не чекають на наш канал
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    if os.name == "nt":                   # у процесі без консолі (pythonw) dup2 не міняє каналу самого процесу: лишився б закритий, і дочірні не запускались би
        import ctypes
        import msvcrt
        k32 = ctypes.WinDLL("kernel32")
        k32.SetStdHandle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
        k32.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))      # STD_INPUT_HANDLE

    def wait():
        try:
            while os.read(pipe, 1024):
                pass
        except OSError:
            pass
        os._exit(0)
    threading.Thread(target=wait, daemon=True).start()


def run_core() -> None:
    """Усередині процесу демо-ядра: спершу сховище в пам'яті, потім звичайний запуск."""
    if not os.environ.get("MOZOK_DEMO"):
        raise SystemExit("Це внутрішній режим demo.py.")
    why = refusal(pathlib.Path(os.environ.get("MOZOK_DATA") or ""))
    if why:
        raise SystemExit(f"Демо-ядро не запущено: {why}.")
    end_with_launcher()
    memory_keyring()
    sys.path.insert(0, str(CORE))
    import demo_data
    demo_data.install(pathlib.Path(os.environ["MOZOK_DATA"]))
    if os.environ.get("MOZOK_DEMO_AGENT"):
        stand_in_agent(pathlib.Path(os.environ["MOZOK_DATA"]))
    made_up_machine(bool(os.environ.get("MOZOK_DEMO_AGENT")))
    import demo_limits
    import demo_router
    demo_limits.install(pathlib.Path(os.environ["MOZOK_DATA"]))
    demo_router.install()
    import demo_page
    demo_page.install()                   # останнім: тягне за собою весь HTTP-адаптер
    from aihome_cc.__main__ import main
    main([])


def router_record(lang: str) -> str:
    """Вигаданий роутер (demo_router.py) уже під'єднано."""
    name = "Demo network" if lang == "en" else "Демо-мережа"
    return f'{{id: demo, type: demo, url: "https://192.168.1.1", user: "", pin: ca, name: "{name}", model: Demo, version: "1.0"}}'


def config_text(port: int, lang: str = "uk") -> str:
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
    enabled: true
mqtt:
  enabled: false
network:
  routers:
    - {router_record(lang)}
vitals:
  weather: weather.home
  power:
    load: sensor.power_now
    solar: sensor.solar_power
    battery_soc: sensor.battery_level
"""


def child_env(data: pathlib.Path, home_port: int, lang: str = "uk", agent: bool = False) -> dict:
    import demo_data
    import demo_home
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MOZOK_", "CC_", "HA_", "CLAUDE")) and k != "AIHOME_HA_CREDENTIALS"}
    env.update(MOZOK_DATA=str(data), MOZOK_HOUSE=str(data / demo_data.HOUSE), MOZOK_VAULT="keyring", MOZOK_OWNER="none", MOZOK_DEMO="1", HA_URL=f"http://127.0.0.1:{home_port}", HA_TOKEN=demo_home.TOKEN, PYTHONUTF8="1", MOZOK_DEMO_LANG=lang,
               CLAUDE_CONFIG_DIR=str(data / "no-claude"))      # налаштувань справжнього Claude Code демо не бачить: там бувають секрети серверів MCP
    if agent:
        env["MOZOK_DEMO_AGENT"] = "1"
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
    """Хтось уже відповідає на порту, або зайняти його не можна: чужа програма тримає мовчки чи Windows зарезервувала."""
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        pass
    with socket.socket() as s:
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)      # щойно закрите демо не лічиться
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def start(port: int = 8797, lang: str = "uk", data: pathlib.Path | None = None, seed=None, agent: bool = False, quiet: bool = False):
    """Запускає заступника й ядро. agent — разом із вигаданим агентом: розмови й доручення працюють. quiet — журнал ядра лише у файл. Повертає (процес ядра, функція зупинки, тека даних, токен)."""
    import demo_data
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
    (data / "config.yaml").write_text(config_text(port, lang), encoding="utf-8")
    demo_data.seed(data, lang)
    if seed:
        seed(data, lang)
    server = demo_home.serve(home_port, lang)
    home = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    home.start()
    while home.is_alive() and not server.started:
        time.sleep(0.05)
    if not server.started:                # без нього демо відкрилось би порожнім
        raise SystemExit(f"Вигаданий дім не запустився на порту {home_port}.")
    proc = subprocess.Popen([sys.executable, "-X", "utf8", str(pathlib.Path(__file__).resolve()), "--core"], cwd=str(data), stdin=subprocess.PIPE, env=child_env(data, home_port, lang, agent),
                            **({"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if quiet else {}))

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
    ap.add_argument("--no-agent", action="store_true", help="no conversations at all (default: a made-up agent with prepared answers)")
    ap.add_argument("--keep", action="store_true", help="do not delete the temporary data folder on exit")
    args = ap.parse_args()
    if args.core:
        return run_core()
    import demo_page
    import demo_seed
    proc, stop, data, token = start(args.port, args.lang, args.data, demo_seed.seed, agent=not args.no_agent)
    print(f"Mozok demo core: http://127.0.0.1:{args.port}   data: {data}")
    if demo_page.web_dir() is not None:
        print(f"Open in a browser: {demo_page.address(args.port, token, args.lang)}")
    print(f"Development window:  ?core=http://127.0.0.1:{args.port}&token={token}")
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
