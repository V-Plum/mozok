"""AppCore — головний async-раннер: конфіг+лог+фасад, двигуни, адаптери, heartbeat."""
from __future__ import annotations
import asyncio
import os
import pathlib
import sys
import threading
import time

from . import agent_choice, approval_params, jobs_state, owner, paths, startup, systemd_sockets
from . import APP_NAME, OWNER_KEY, __version__
from .config import Config
from .logging_setup import setup as setup_log
from .events import AlertBus, NEW, RESOLVED
from .extensions import ext
from .facade import ServiceFacade
from .notifier import Notifier
from . import checks as checks_mod
from . import generic_watch
from . import radio
from . import network as network_mod
from . import voice as voice_mod
from . import ha_link
from .home import link
from . import plugin_words
from .plugins import Plugins
from .telegram import TelegramSettings
from .actions import Action, ActionRegistry, Journal
from . import builtin_actions
from .engines.watchdog_engine import WatchdogEngine
from .engines.collector_client import CollectorClient
from .engines.jobs_engine import JobsEngine
from .jobs import JobRegistry
from .services import ServiceSupervisor
from .lifecycle import Lifecycle
from .web_access import WebAccess, lan_addresses
from .web_push import WebPush
from .owner_access import OwnerAccess
from .owner_console import PATH as OWNER_PATH, OwnerConsole
from .web_tls import Tls
from .agents import AgentRegistry
from .mcp_servers import McpRegistry
from .agent_gateway import AgentGateway, load_agent_token
from .mcp_http import Links
from . import backups as backups_mod
from .backups import Backups
from .updates import Updates
from .errands import Errands
from . import snapshot as snapshot_mod
from .ha_ops import HaOps
from . import ha_ops as ha_ops_mod
from .data import BehaviorData, HouseModel
from .vitals import Vitals
from .chats import ChatRegistry
from .codex_cli import CodexCli
from .codex_mcp import CodexMcp
from .skills import AgentKit
from .beat import Beat
from .assistant import Assistant, AssistantEngine
from .onboarding import Onboarding
from .engines.agents_engine import AgentsEngine
from .adapters.http_api import HttpApi, load_token, open_read_until
from .adapters.mqtt_adapter import MqttAdapter
from .adapters.mcp_server import McpServer



def _web_dir() -> str | None:
    """Сторінки застосунку для браузера: поруч із кодом в інсталяторі або збірка в репозиторії."""
    return next((str(p) for p in (paths.CODE / "web", paths.CODE.parent / "app" / "build") if (p / "index.html").is_file()), None)


class AppCore:
    def __init__(self, config_path: pathlib.Path | None = None):
        paths.ensure()
        self.config = Config(config_path or paths.CONFIG)
        open_read = open_read_until()         # до створення токенів: за ними видно, чи це перша установка (AH-255)
        load_token()                          # файл потрібен хосту терміналів ще до старту HTTP
        self.log = setup_log(paths.LOGS, self.config.get("core.log_level", "INFO"))
        # AH-261: порт зайнятий — виходимо, ще нічого не запустивши (другий екземпляр не має вдруге ганяти вартового й завдання).
        if not systemd_sockets.held(self.config.get("http.port", 8787)) and self.config.get("http.enabled"):      # порт, який systemd тримає для нас, вільний лише для нас
            holder = startup.who_holds(self.config.get("http.host", "127.0.0.1"), self.config.get("http.port", 8787))
            if holder != "free":
                self.log.error("порт %s уже тримає %s — це ядро не запускається", self.config.get("http.port", 8787),
                               "інше ядро Mozok" if holder == "mozok" else "інша програма")
                raise SystemExit(startup.EXIT_SECOND if holder == "mozok" else startup.EXIT_PORT)
        from . import vault_file
        vault_file.install()                                                   # AH-317: у Linux без сховища паролів ядро не працює
        from .seal import Seal
        self.seal = Seal(self.log)                                             # AH-269: печатка файлів стану
        from . import profile                                                  # AH-218: до модулів — вони читають файли один раз
        brought = profile.apply(self.config, self.seal, self.log)
        self.bus = AlertBus(self.log)
        self.facade = ServiceFacade(self.config, self.bus, self.log)
        self.bus.subscribe(plugin_words.Kept(self.log).heard)                  # AH-330
        self.facade.plugins = Plugins(self.facade, self.log, seal=self.seal)          # AH-159
        self.facade.plugins.load_early()                                       # AH-248: власний вартовий, вікно тиші й запасні входи — до модулів

        # підписники шини: лог + нотифікатор (гейт notify читається ЖИВЦЕМ з конфіга).
        self.bus.subscribe(self._log_alert)
        self.facade.telegram = TelegramSettings()
        self.facade.checks = checks_mod.CheckRegistry()
        link.bind(self.config)
        generic_watch.telegram = self.facade.telegram
        if ext.watch is None:
            generic_watch.register(self.facade.checks)
        self.facade.jobs = JobRegistry(self.log)
        self.facade.services = self.facade.jobs.services = ServiceSupervisor(self.log)      # AH-177
        self.facade.lifecycle = Lifecycle(self.facade, self.log)
        self.facade.jobs.hold_fn = self.facade.lifecycle.held
        self.facade.web = web = WebAccess(self.log, seal=self.seal, need_key=os.name != "nt", near=os.name != "nt")            # AH-287: і сеансів пристроїв
        web.tls = Tls(self.log, web.used() and not owner.closed(OWNER_KEY), seal=self.seal, addresses=lan_addresses)      # AH-187
        self.facade.owner = OwnerAccess(web, self.log, self.seal.vault) if owner.closed(OWNER_KEY) else None      # AH-317: вікна немає, власник — браузер
        # agents.enabled: false — агентів немає зовсім: хост терміналів не запускається, запити до агентів відхиляє API.
        from .agent_place import place as agent_place
        self.facade.agents_why = agent_place.refusal(bool(OWNER_KEY) or owner.closed(OWNER_KEY))          # AH-321: на Linux — лише окремим користувачем
        if not self.facade.agents_why and agent_place.separate():              # ...і лише коли він не може підмінити код, який запускає ядро
            from . import os_trust
            self.facade.agents_why = os_trust.refusal((paths.CODE, sys.prefix, sys.base_prefix if sys.base_prefix not in ("/usr", "/usr/local") else None, paths.HOUSE, paths.DATA), self.facade.jobs.definitions())
        self.facade.agents_on = bool(self.config.get("agents.enabled", True)) and not self.facade.agents_why
        if self.facade.agents_why:
            self.log.warning("агентів вимкнено: %s", self.facade.agents_why)
        place = agent_place.current(self.log) if self.facade.agents_on else None
        if place is not None:
            from .os_trust import refusal
            self.facade.jobs.vet = lambda d: refusal((), [d])                  # завдання, додані на ходу, — з тією самою перевіркою
        if place is None:
            self.facade.agents = AgentRegistry(self.log, self.config.get("agents.host_port", 8791), spawn_host=self.facade.agents_on)
        else:
            from .agent_place.terminals import PlaceRegistry
            self.facade.agents = PlaceRegistry(self.log, place, make_ready=lambda: self.facade.kit.make_ready())
        if place is None:
            self.facade.mcp = McpRegistry(self.log)
        else:
            from .agent_place.mcp import PlaceMcp                              # AH-329
            self.facade.mcp = PlaceMcp(self.log, place)
        codex = CodexCli(self.log) if place is None else CodexCli(self.log, exe=place.codex, spawn=place.spawn)      # AH-237, AH-326
        self.facade.mcp_codex = CodexMcp(self.log, codex, own_login=place is None)
        self.notifier = Notifier(self.log, self.config, self.facade.mute_until, self.facade.telegram)
        self.facade.journal = Journal()
        from .unknowns import Unknowns
        self.facade.unknowns = Unknowns(self.log)                              # AH-270
        self.facade.journal.on_unknown = self.facade.unknowns.add
        if brought:
            self.facade.journal.add("ядро", "profile.import", brought.startswith("Налаштування перенесено"), brought)
        jobs_state.tell(self.facade, self.log)       # AH-260, AH-311
        self.facade.actions = ActionRegistry(self.facade.journal, self.log, mask=lambda p: approval_params.masked(self.facade, p),
                                             scrub=lambda p, text: approval_params.scrubbed(self.facade, p, text))
        builtin_actions.register(self.facade)
        for action, ok, text in self.facade.web.notes:                         # що печатка сказала про файли доступу з мережі
            self.facade.journal.add("ядро", action, ok, text)
        self.facade.web.notes, self.facade.web.tell = [], lambda action, ok, text: self.facade.journal.add("ядро", action, ok, text)
        try:                                                                   # оболонка повернула попередню версію (AH-280): слід у журналі
            from . import shell_update
            shell_update.note(self.facade.journal, self.log)
            from . import linux_update                                         # те саме на сервері (AH-318)
            linux_update.note(self.facade.journal, self.log)
        except Exception as e:                                                 # noqa: BLE001 — нотатка не має зірвати старт
            self.log.warning("повернення версії: нотатку не записано: %r", e)
        from .standing_rules import Rules
        self.facade.gateway = AgentGateway(self.facade, self.log, rules=Rules(seal=self.seal))      # AH-287: і сталих дозволів
        self.facade.links = Links()
        self.facade.backups = Backups(self.facade, self.log)
        self.facade.backups.recover()                                          # AH-270: лише ядро: завданням за розкладом «Вхідних» не видно
        backups_mod.register(self.facade.checks, self.facade.backups)
        from . import backup_verify                                            # AH-262: чи з копій справді відновлюється
        self.facade.backups.verify = backup_verify.Verify(self.facade.backups, self.log)
        backup_verify.register(self.facade, self.facade.backups.verify)
        self.facade.jobs.last_ok_fn = self.facade.backups.last_ok_for_job      # AH-177: надолуження за журналами копій
        self.facade.updates = Updates(self.log)
        from .update_review import Reviews
        self.facade.reviews = Reviews(self.facade, self.log)
        from . import protect as protect_mod
        self.facade.protect = protect_mod.Protect(self.facade, self.log, seal=self.seal)
        protect_mod.register(self.facade.checks, self.facade.protect)
        self.facade.ops = HaOps(self.facade, self.log)
        ha_ops_mod.jobs_registry = self.facade.jobs      # AH-177: плановий перезапуск ПК — завдання ядра після міграції
        self.facade.model = HouseModel(self.facade, self.log)
        self.facade.behavior = BehaviorData(self.facade, self.log)
        from . import adapt as adapt_mod                                         # AH-197: до пульсу дому — він читає шар
        self.facade.adapt = adapt_mod.Adapt(self.facade, self.log, seal=self.seal)
        adapt_mod.register(self.facade.checks, self.facade.adapt)
        self.facade.vitals = Vitals(self.facade, self.log)
        from .role_store import RoleStore
        self.facade.roles = RoleStore(self.facade, self.log, seal=self.seal)         # AH-302: до розмов і доручень — вони питають, чи є така роль
        self.facade.chats = ChatRegistry(self.log, f"http://127.0.0.1:{self.config.get('http.port', 8787)}", place=place, seal=self.seal, codex=codex)
        self.facade.chats.perms.tell = lambda action, ok, text: self.facade.journal.add("ядро", action, ok, text)
        for action, ok, text in self.facade.chats.perms.notes:                       # що печатка сказала про дозволи розмов
            self.facade.journal.add("ядро", action, ok, text)
        self.facade.chats.perms.notes = []
        self.facade.errands = Errands(self.facade, self.log, seal=self.seal)         # AH-203
        for action, ok, text in self.facade.errands.notes:                           # що печатка сказала про сталі дозволи доручень
            self.facade.journal.add("ядро", action, ok, text)
        self.facade.errands.notes = []
        from .second_opinion import SecondOpinion
        self.facade.opinions = SecondOpinion(self.facade, self.log, place=place)                  # AH-236
        from .board import Board
        self.facade.board = Board(self.facade, self.log)                             # AH-234
        self.facade.chats.on_rule = self.facade.errands.rule_changed                 # AH-295: дозвіл із розмови доручення — в усі його запуски
        self.facade.chats.snapshot_fn = lambda: snapshot_mod.build(self.facade)      # AH-229
        self.facade.chats.limits_fn = lambda: self.facade.agents.limits() if self.facade.agents else None   # AH-176
        self.facade.kit = AgentKit(self.config, self.log, f"http://127.0.0.1:{self.config.get('http.port', 8787)}")      # AH-184
        self.facade.agents.kit = self.facade.chats.kit = self.facade.kit
        self.facade.kit.place = place
        self.facade.beat = Beat(self.config, self.log)                        # AH-183: серцебиття в HA без MQTT
        self.facade.assistant = Assistant(self.facade, self.log, seal=self.seal)
        self.facade.mqtt_connected = lambda: False
        self.facade.setup = Onboarding(self.facade, self.log)
        self.facade.chats.choice = agent_choice.Choice(self.config, self.facade.chats, self.facade.setup._login)      # AH-345
        self.facade.agents_on and self.facade.chats.choice.shown()                                             # звірка входу йде у фоні: сторінки дістануть уже відому відповідь
        self.facade.profile = profile.Profile(self.facade, self.seal)
        load_agent_token()                    # файл має існувати до першого виклику MCP-проксі
        # Інциденти (AH-202): сплеск пов'язаних збоїв — одна подія й одне сповіщення; одинокі проблеми йдуть, як ішли.
        if self.config.get("incidents.enabled", True):
            from .incidents import Incidents

            def group_of(key):
                cid = self.facade.checks.owner(key)
                if cid is None:
                    return ("ha", checks_mod.GROUPS["ha"]) if key.startswith("ha:") else None
                group = self.facade.checks.get(cid).group
                return group, checks_mod.GROUPS.get(group, group)
            self.facade.incidents = Incidents(self.log, self.notifier.on_alert, self.notifier.announce, group_of, self.facade.journal)
            self.facade.incidents.start()
            self.bus.subscribe(self.facade.incidents.on_alert)
        else:
            self.bus.subscribe(self.notifier.on_alert)

        self.facade.push = WebPush(self.facade, self.log, seal=self.seal)      # AH-210: ті самі сповіщення — на під'єднані телефони
        self.notifier.also, web.push_ids, web.on_rekey = self.facade.push.alert, self.facade.push.on_ids, self.facade.push.forget
        self.advert = ha_link.Advert(web, self.log, lan_addresses)             # AH-186: Home Assistant сам знаходить Mozok
        self.engines = [JobsEngine(self.facade, self.log)]
        if self.facade.agents_on:
            self.engines.append(AgentsEngine(self.facade, self.log))
        if self.config.get("engines.watchdog.enabled"):
            self.engines.append(WatchdogEngine(
                self.facade, self.log,
                interval_sec=self.config.get("engines.watchdog.interval_sec", 900),
                interval_key="engines.watchdog.interval_sec"))
        if self.config.get("engines.collector.enabled") and paths.house("behavior", "collector.py").is_file():
            collector = CollectorClient(self.facade, self.log)            # AH-182: збирає окремий процес
            self.engines.append(collector)
            self.facade.actions.register(Action("collector.restart", "Перезапустити колектор", "confirm",
                                                "Процес колектора запише буфер, завершиться й стартує знову. Пропущене за цей час він "
                                                "дочитає з історії Home Assistant.", lambda _p: collector.restart(), target="Колектор подій", params={}))
        self.radio = radio.RadioWatch(self.facade, self.log)          # AH-180: ланцюг MQTT → Zigbee → Thread
        radio.register(self.facade.checks, self.radio)
        self.engines.append(self.radio)
        self.facade.network = network_mod.Network(self.facade, self.log)      # AH-181: роутер, точки, клієнти
        from . import home as home_mod
        self.facade.home = home_mod.link                                          # з'єднання з Home Assistant — одне на ядро
        self.facade.voice = voice_mod.Voice(self.facade, self.log)                # AH-196: голосові звернення
        network_mod.register(self.facade.checks, self.facade.network)
        self.engines.append(self.facade.network)
        from . import security as security_mod                                    # AH-204: вартовий безпеки дому — лише читає й показує
        self.facade.security = security_mod.Security(self.facade, self.log)
        security_mod.register(self.facade.checks, self.facade.security)
        self.engines.append(self.facade.security)
        from .ha_changes import HaChanges                                        # AH-205: що змінилось в автоматизаціях і хто змінив
        self.facade.ha_changes = HaChanges(self.facade, self.log)
        self.engines.append(self.facade.ha_changes)
        from . import device_health                                              # AH-208: батарейки, мовчазні пристрої, слабкі ланки Zigbee
        self.facade.device_health = self.radio.devices = device_health.DeviceHealth(self.facade, self.log)
        device_health.register(self.facade.checks, self.facade.device_health)
        self.engines.append(self.facade.device_health)
        if self.facade.agents_on:                                                # AH-170: запити агентів — у приватний чат власника
            from .tg_approve import TgApprove
            self.facade.tg_approve = TgApprove(self.facade, self.log, seal=self.seal)
            self.facade.chats.on_ask = self.facade.tg_approve.wake                # AH-305: дозволи й питання розмов
            self.engines.append(self.facade.tg_approve)
        self.facade.plugins.load_all()                                           # останніми — їм потрібен увесь фасад
        if ext.watch_by in self.facade.plugins.failed():
            generic_watch.register(self.facade.checks, free=True)                    # перевірок плагіна немає — хоча б загальні
        self.engines += self.facade.plugins.engines
        if ext.helper is None:                                                   # власного наглядача помічника дім не має
            a = self.facade.assistant                                            # ім'я — лише в сесії з терміналом: туди ж іде й голос (voice.py)
            self.facade.agents.helper_name = lambda: a.conf().get("name") if a.conf().get("enabled") and a.via() == "session" else None
            if self.facade.agents_on:                                            # без агентів помічника нема кому запускати
                self.engines.append(AssistantEngine(self.facade, self.log))
                from .assistant_asks import AssistantAsks
                a.asks = a.talk.asks = AssistantAsks(self.facade, self.log, a)        # AH-351: його запити — кнопками в тому ж чаті
                self.engines.append(a.asks)
                wakes = (self.facade.tg_approve.wake, a.asks.wake)
                self.facade.chats.on_ask = lambda: [w() for w in wakes]

        for e in self.engines:
            self.facade.register_engine(e.name, e)

        self.http = HttpApi(self.facade, self.log,
                            self.config.get("http.host", "127.0.0.1"),
                            self.config.get("http.port", 8787),
                            self.config.get("http.web_dir") or _web_dir(), open_read=open_read) \
            if self.config.get("http.enabled") else None
        self.mqtt = MqttAdapter(self.facade, self.log, self.config.get("mqtt", {}))
        self.radio.mqtt, self.mqtt.tap = self.mqtt, self.radio
        self.mcp = McpServer(self.facade, self.log, self.config.get("mcp.enabled", False))
        self.facade.mqtt_connected = lambda: self.mqtt._connected
        self.facade.lifecycle.publish_state = lambda v: (self.mqtt.publish_life(v), self.facade.beat.close(v))
        self._stop = None
        self._loop = None
        self.facade.lifecycle.stop_core = self._request_stop

    def _learn_home(self):
        """Вид і версія Home Assistant могли змінитись або ще не відомі (дім, під'єднаний до AH-159)."""
        try:
            if link.configured():
                link.refresh()
        except Exception as e:               # noqa: BLE001 — недоступний HA покаже вартовий
            self.log.info("Home Assistant: вид установки поки не визначено (%s)", e)

    def _request_stop(self):
        if self._loop is not None and self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)

    def _log_alert(self, alert):
        tag = "НОВА" if alert.kind == NEW else "відновлено"
        self.log.info("[alert:%s/%s] %s: %s", tag, alert.severity, alert.source, alert.message)

    async def _heartbeat_loop(self, stop: asyncio.Event):
        alive_tick = float(self.config.get("core.alive_tick_sec", 5))
        last_hb = 0.0
        while not stop.is_set():
            self.facade.mark_alive()       # anti-zombie: живе, поки цикл крутиться
            hb_period = float(self.config.get("mqtt.heartbeat_sec", 30))  # живцем
            now = time.time()
            if now - last_hb >= hb_period:
                try:
                    self.mqtt.publish_heartbeat()
                except Exception as e:
                    self.log.warning("heartbeat publish впав: %r", e)
                last_hb = now
            try:
                await asyncio.wait_for(stop.wait(), timeout=alive_tick)
            except asyncio.TimeoutError:
                pass

    async def run(self):
        self.log.info("=== %s v%s стартує ===", APP_NAME, __version__)
        self.mqtt.start()
        self.mcp.start()
        self.facade.beat.start()
        self.facade.push.start()
        self.advert.start()
        threading.Thread(target=self._learn_home, daemon=True).start()

        stop = self._stop = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._loop.call_later(90, startup.clear_crash, paths.STATE / "core_crash.json")   # протрималось півтори хвилини — старий запис про падіння вже не про це ядро
        # кожен рушій під наглядом: упав поза своїм ходом — перезапускається сам і решту не тягне (AH-261)
        tasks = [asyncio.create_task(startup.guarded(e, stop, self.log, self.facade.update_engine)) for e in self.engines]
        tasks.append(asyncio.create_task(self._heartbeat_loop(stop)))
        if self.http:
            tasks.append(asyncio.create_task(self.http.serve(stop)))
        channel = systemd_sockets.channel(OWNER_PATH) if self.facade.owner is not None else None
        if channel is not None:
            tasks.append(asyncio.create_task(OwnerConsole(self.facade.owner, self.facade.journal, self.log).serve(stop, channel)))
        self.log.info("двигунів активно: %d; адаптери піднято", len(self.engines))

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            pass
        finally:
            stop.set()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.facade.push.stop()
            self.advert.stop()
            self.facade.services.stop_all()
            self.mqtt.stop()
            self.mcp.stop()
            self.log.info("=== %s зупинено ===", APP_NAME)

    def run_forever(self):
        try:
            asyncio.run(self.run())
        except KeyboardInterrupt:
            self.log.info("отримано KeyboardInterrupt — вихід")
        except Exception as e:                # ядро впало в роботі: запис «чому» для оболонки й вікна (AH-261)
            self.log.exception("ядро впало: %r", e)
            startup.note_crash(paths.STATE / "core_crash.json", e, __version__, "run")
            raise
        code = self.facade.lifecycle.exit_code()
        if code:
            raise SystemExit(code)
