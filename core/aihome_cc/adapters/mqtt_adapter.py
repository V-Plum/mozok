"""MQTT-адаптер → Home Assistant: heartbeat (сторож над сторожем) + Discovery-
телеметрія + базове керування. Ядро — MQTT-КЛІЄНТ (вихідний конект), тож
Windows-машина не відкриває портів назовні.

Живість (anti-zombie), два незалежні механізми:
  1. availability + LWT — брокер миттєво публікує 'offline', якщо конект ядра впав
     (мертвий процес);
  2. state 'alive' з expire_after — HA сам гасить сутність, якщо heartbeat мовчить
     (завислий/зомбі-процес: heartbeat шлеться з ГОЛОВНОГО циклу, тож зависання
     циклу зупиняє його).

Керування (M1): підписка на base/cmd/<dotted> → фасад валідує проти дозволеного
набору → застосовує → підтверджує. Небезпечне/секьюриті-критичне не приймається.
Вмикається лише коли mqtt.enabled=true І є пароль (secrets.local.yaml).
"""
from __future__ import annotations
import json

from ..extensions import ext
from ..facade import ServiceFacade
from .. import secrets as secrets_mod


class MqttAdapter:
    def __init__(self, facade: ServiceFacade, log, cfg: dict):
        self.facade = facade
        self.log = log
        self.cfg = cfg
        self.base = cfg.get("base_topic", "aihome/cc")
        self.disc = cfg.get("discovery_prefix", "homeassistant")
        self.client = None
        self._connected = False
        self.state_client = None          # AH-177: стан життя (running / stopped / restarting / lost)
        self._life = "running"
        self.tap = None                   # radio.RadioWatch (AH-180): слухає службові теми на цьому ж з'єднанні
        self.refused = ""                 # чому брокер відмовив у вході

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def enabled(self) -> bool:
        """Клієнта створено: MQTT увімкнено, пароль є."""
        return self.client is not None

    @property
    def t_loop(self):
        return f"{self.base}/loop"

    def publish_loop(self, nonce: str) -> bool:
        """Контрольне повідомлення самому собі (не retained)."""
        c = self.client
        return bool(c and self._connected and c.publish(self.t_loop, nonce).rc == 0)

    # ---- топіки ----
    @property
    def t_avail(self):
        return f"{self.base}/availability"

    @property
    def t_alive(self):
        return f"{self.base}/alive"

    @property
    def t_life(self):
        """Стан життя Mozok (retained): running | stopped | restarting | lost (LWT брокера)."""
        return f"{self.base}/state"

    def _start_state_client(self, mqtt, pw, host, port):
        """Друге з'єднання лише заради власного LWT: у клієнта MQTT він один, а наявний зайнятий availability."""
        try:
            try:
                c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="aihome_cc_state")
            except (AttributeError, TypeError):
                c = mqtt.Client(client_id="aihome_cc_state")
            c.username_pw_set(self.cfg.get("user"), pw)
            c.will_set(self.t_life, "lost", qos=1, retain=True)
            c.on_connect = lambda client, *a: client.publish(self.t_life, self._life, qos=1, retain=True)
            c.reconnect_delay_set(min_delay=5, max_delay=120)
            c.connect_async(host, port, keepalive=60)
            c.loop_start()
            self.state_client = c
        except Exception as e:      # noqa: BLE001 — стан життя не має валити решту адаптера
            self.log.warning("MQTT: з'єднання стану життя не піднято: %r", e)

    def publish_life(self, value: str) -> None:
        """running на старті; stopped — вийшли свідомо; restarting — оболонка перезапускає ядро.
        Після stopped/restarting з'єднання закривається чисто, тож LWT «lost» не спрацьовує."""
        self._life = value
        c = self.state_client
        if c is None:
            return
        info = c.publish(self.t_life, value, qos=1, retain=True)
        if value != "running":
            try:
                info.wait_for_publish(timeout=2)
            except Exception:      # noqa: BLE001
                pass
            c.disconnect()
            c.loop_stop()
            self.state_client = None

    def t_state(self, leaf):
        return f"{self.base}/{leaf}"

    def _device(self):
        return {
            "identifiers": ["aihome_control_center"],
            "name": self.cfg.get("device_name") or "Mozok",
            "manufacturer": "Mozok",
            "model": "Core",
        }

    def start(self):
        if not self.cfg.get("enabled"):
            self.log.info("MQTT-адаптер вимкнено (mqtt.enabled=false) — heartbeat у HA НЕ активний")
            return
        pw = secrets_mod.get(self.cfg.get("password_secret", ""))
        if not pw:
            self.log.warning("MQTT увімкнено, але пароль (secrets.local.yaml:%s) відсутній — "
                             "адаптер не стартує", self.cfg.get("password_secret"))
            return
        try:
            import paho.mqtt.client as mqtt
        except Exception as e:
            self.log.warning("paho-mqtt недоступний (%r) — MQTT-адаптер не стартує", e)
            return

        # сумісність paho 1.x/2.x
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="aihome_cc")
        except (AttributeError, TypeError):
            client = mqtt.Client(client_id="aihome_cc")

        client.username_pw_set(self.cfg.get("user"), pw)
        client.will_set(self.t_avail, "offline", retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self.client = client
        host, port = self.cfg.get("host"), int(self.cfg.get("port", 1883))
        # 25.12.2026 (AH-135): після блекауту ядро стартує раніше за DNS/HA. Синхронний connect()
        # кидав gaierror і адаптер здавався назавжди. connect_async + loop_start: потік paho
        # (loop_forever(retry_first_connection=True)) сам повторює і перше з'єднання, і розриви.
        client.reconnect_delay_set(min_delay=5, max_delay=120)
        self._host = f"{host}:{port}"
        try:
            client.connect_async(host, port,
                                 keepalive=max(60, int(self.cfg.get("heartbeat_sec", 30)) * 2))
        except Exception as e:  # лише помилки параметрів; мережеві йдуть у цикл повторів
            self.log.warning("MQTT connect_async до %s:%s не вдався (%r) — працюємо без HA-виходу",
                             host, port, e)
            self.client = None
            return
        client.on_connect_fail = self._on_connect_fail
        client.loop_start()
        self._start_state_client(mqtt, pw, host, port)
        self.log.info("MQTT-адаптер під'єднується до %s:%s (base=%s), повтори 5–120 с",
                      host, port, self.base)

    def _on_connect_fail(self, client, userdata, *args):
        # не спамити лог кожною спробою: перша і далі кожна 10-та
        self._fails = getattr(self, "_fails", 0) + 1
        if self._fails == 1 or self._fails % 10 == 0:
            self.log.warning("MQTT %s недоступний (спроба %d) — повторюю", self._host, self._fails)

    def _on_connect(self, client, userdata, flags, rc, *args):
        failed = getattr(rc, "is_failure", None)
        if (failed if failed is not None else rc != 0):
            self.refused = str(rc)
            self.log.warning("MQTT брокер відмовив у з'єднанні: %s", rc)
            return
        if getattr(self, "_fails", 0):
            self.log.info("MQTT з'єднання встановлено після %d невдалих спроб", self._fails)
        self._fails = 0
        self._connected = True
        self.refused = ""
        client.publish(self.t_avail, "online", retain=True)
        self._publish_discovery()
        self._publish_control_states()
        client.subscribe(f"{self.base}/cmd/#")
        if self.tap is not None:
            client.subscribe([(t, 0) for t in self.tap.topics()])
        self.log.info("MQTT під'єднано, Discovery+стани опубліковано, підписка на cmd/#")

    # керовані ключі → як подавати їх стан у HA
    _CONTROL_KEYS = {
        "engines.watchdog.notify": lambda v: "on" if v else "off",
        "engines.watchdog.interval_sec": lambda v: str(v),
        "mqtt.heartbeat_sec": lambda v: str(v),
    }

    def _publish_control_states(self):
        if not (self.client and self._connected):
            return
        for key, fmt in self._CONTROL_KEYS.items():
            self.client.publish(f"{self.base}/state/{key}",
                                fmt(self.facade.writable_state(key)), retain=True)

    def _publish_one_state(self, key):
        fmt = self._CONTROL_KEYS.get(key)
        if fmt and self.client:
            self.client.publish(f"{self.base}/state/{key}",
                                fmt(self.facade.writable_state(key)), retain=True)

    def _publish_discovery(self):
        exp = int(self.cfg.get("expire_after", 90))
        avail = [{"topic": self.t_avail, "payload_available": "online",
                  "payload_not_available": "offline"}]
        dev = self._device()

        def disc(kind, obj_id, cfg):
            topic = f"{self.disc}/{kind}/aihome_cc/{obj_id}/config"
            # unique_id + object_id у чистій формі → детермінований entity_id
            # <kind>.aihome_control_center_<obj_id>, без липкості старих реєстрацій
            cfg.update({"device": dev,
                        "unique_id": f"aihome_control_center_{obj_id}",
                        "object_id": f"aihome_control_center_{obj_id}"})
            self.client.publish(topic, json.dumps(cfg, ensure_ascii=False), retain=True)

        # назви БЕЗ префікса «AIHome» — його дає пристрій (уникаємо подвоєння в entity_id)
        # «Ядро живе» — connectivity: LWT миттєво + expire_after ловить зомбі
        disc("binary_sensor", "core_alive", {
            "name": "Core Alive", "device_class": "connectivity",
            "state_topic": self.t_alive, "payload_on": "online", "payload_off": "offline",
            "expire_after": exp, "availability": avail,
        })
        disc("sensor", "mozok_state", {        # AH-177: без availability — «lost» має бути видно, а не «недоступно»
            "name": "Mozok State", "state_topic": self.t_life, "icon": "mdi:brain",
            "device_class": "enum", "options": ["running", "stopped", "restarting", "lost"],
        })
        disc("sensor", "watchdog_problems", {
            "name": "Watchdog Problems",
            "state_topic": self.t_state("watchdog/problem_count"),
            "availability": avail, "unit_of_measurement": "шт",
        })
        disc("binary_sensor", "ha_reachable", {
            "name": "HA Reachable", "device_class": "connectivity",
            "state_topic": self.t_state("watchdog/ha_reachable"),
            "payload_on": "yes", "payload_off": "no", "availability": avail,
        })
        # колектор
        disc("sensor", "collector_rate", {
            "name": "Collector Rate", "state_topic": self.t_state("collector/rate"),
            "availability": avail, "unit_of_measurement": "под/с", "icon": "mdi:pulse",
        })
        disc("sensor", "collector_events", {
            "name": "Collector Events", "state_topic": self.t_state("collector/events"),
            "availability": avail, "unit_of_measurement": "под", "icon": "mdi:database-import",
        })
        # Помічник під власним наглядачем дому; ідентифікатори й теми сталі, назву дає плагін
        if ext.helper is not None:
            disc("binary_sensor", "jarvis_alive", {
                "name": f"{ext.helper.name} Alive", "device_class": "connectivity",
                "state_topic": self.t_state("jarvis/alive"),
                "payload_on": "online", "payload_off": "offline", "availability": avail,
            })
            disc("sensor", "jarvis_heartbeat_age", {
                "name": f"{ext.helper.name} Heartbeat Age", "state_topic": self.t_state("jarvis/heartbeat_age"),
                "availability": avail, "unit_of_measurement": "хв", "icon": "mdi:heart-pulse",
            })
        elif self._plugins_broken():         # наглядач є, але зараз не завантажився: сутність лишається, помічника не видно
            self.client.publish(self.t_state("jarvis/alive"), "offline")
        else:                                # старі версії оголошували ці сутності всім: прибираємо (порожній збережений запис)
            for kind, obj_id in (("binary_sensor", "jarvis_alive"), ("sensor", "jarvis_heartbeat_age")):
                self.client.publish(f"{self.disc}/{kind}/aihome_cc/{obj_id}/config", "", retain=True)

        # ── КЕРУВАННЯ (command_topic → фасад; стани публікуємо retain) ──
        def cset(key):  # command-топік для set_config
            return f"{self.base}/cmd/set/{key}"

        def sstate(key):  # state-топік керованого значення
            return f"{self.base}/state/{key}"

        disc("switch", "notify", {
            "name": "Notifications", "command_topic": cset("engines.watchdog.notify"),
            "state_topic": sstate("engines.watchdog.notify"),
            "payload_on": "on", "payload_off": "off",
            "availability": avail, "entity_category": "config", "icon": "mdi:bell-ring",
        })
        disc("number", "watchdog_interval", {
            "name": "Watchdog Interval", "command_topic": cset("engines.watchdog.interval_sec"),
            "state_topic": sstate("engines.watchdog.interval_sec"),
            "min": 60, "max": 3600, "step": 30, "unit_of_measurement": "с", "mode": "box",
            "availability": avail, "entity_category": "config", "icon": "mdi:timer-cog",
        })
        disc("number", "heartbeat", {
            "name": "Heartbeat Interval", "command_topic": cset("mqtt.heartbeat_sec"),
            "state_topic": sstate("mqtt.heartbeat_sec"),
            "min": 10, "max": 300, "step": 5, "unit_of_measurement": "с", "mode": "box",
            "availability": avail, "entity_category": "config", "icon": "mdi:heart-cog",
        })
        disc("button", "maintenance_self", {
            "name": "Maintenance (self) 30m",
            "command_topic": f"{self.base}/cmd/action/maintenance_self",
            "availability": avail, "icon": "mdi:wrench-clock",
        })
        disc("button", "maintenance_ha", {
            "name": "Maintenance (HA) 30m",
            "command_topic": f"{self.base}/cmd/action/maintenance_ha",
            "availability": avail, "icon": "mdi:wrench-clock",
        })

    def _plugins_broken(self) -> bool:
        plugins = getattr(self.facade, "plugins", None)
        return bool(plugins is not None and plugins.broken())

    # ---- викликається з ГОЛОВНОГО циклу (anti-zombie) ----
    def publish_heartbeat(self):
        if not (self.client and self._connected):
            return
        self.client.publish(self.t_alive, "online")
        tel = self.facade.telemetry()
        wd = tel.get("watchdog", {})
        if wd:
            self.client.publish(self.t_state("watchdog/problem_count"),
                                str(wd.get("problem_count", 0)))
            self.client.publish(self.t_state("watchdog/ha_reachable"),
                                "yes" if wd.get("ha_reachable") else "no")
        col = tel.get("collector", {})
        if col:
            self.client.publish(self.t_state("collector/rate"), str(col.get("in_per_sec", 0)))
            self.client.publish(self.t_state("collector/events"), str(col.get("events_in", 0)))
        helper = tel.get(ext.helper.engine, {}) if ext.helper else {}
        if helper:
            self.client.publish(self.t_state("jarvis/alive"),
                                "online" if helper.get("alive") else "offline")
            age = helper.get("heartbeat_age_min")
            if age is not None:
                self.client.publish(self.t_state("jarvis/heartbeat_age"), str(age))

    def _on_disconnect(self, client, userdata, *args):
        self._connected = False
        self.log.info("MQTT відключено")

    def _on_message(self, client, userdata, msg):
        try:
            topic = msg.topic
            if self.tap is not None and self.tap.on_message(topic, msg.payload):
                return
            payload = msg.payload.decode("utf-8", "replace").strip()
            if "/cmd/set/" in topic:
                key = topic.split("/cmd/set/", 1)[1]
                ok, why = self.facade.set_config(key, payload)
                self.log.info("MQTT set %s=%s → %s (%s)", key, payload,
                              "ok" if ok else "reject", why)
                if ok:
                    self._publish_one_state(key)
            elif "/cmd/action/" in topic:
                self._handle_action(topic.split("/cmd/action/", 1)[1])
            else:
                self.log.info("MQTT cmd невідомий топік: %s", topic)
        except Exception as e:
            self.log.warning("MQTT cmd розбір впав: %r", e)

    def _handle_action(self, name):
        if name == "maintenance_self":
            ok, why = self.facade.trigger_maintenance("self", 30)
        elif name == "maintenance_ha":
            ok, why = self.facade.trigger_maintenance("ha", 30)
        else:
            self.log.info("MQTT невідома дія: %s", name)
            return
        self.log.info("MQTT дія %s → %s (%s)", name, "ok" if ok else "fail", why)

    def stop(self):
        if self.client:
            try:
                self.client.publish(self.t_avail, "offline", retain=True)
                self._connected = False
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:
                pass
            self.log.info("MQTT-адаптер зупинено")
