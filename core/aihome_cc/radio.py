"""Ланцюг «MQTT → Zigbee → Thread» (AH-180): одразу видно, яка саме ланка зламалась.

Навантаження мінімальне, бо майже все — пасивно, на вже наявному з'єднанні ядра з брокером:
  * стан моста, доступність пристроїв і звіт `bridge/health` Zigbee2MQTT публікує сам (retained). У звіті є
    лічильник повідомлень кожного пристрою, тож «мережа жива» — це різниця двох звітів, без підписки на пристрої;
  * власна петля: раз на хвилину ядро надсилає одне повідомлення й чекає його назад — це відрізняє «брокер
    приймає з'єднання» від «повідомлення справді ходять»;
  * радіохаб (SLZB) і OTBR — по одному короткому HTTP-запиту раз на 5 хв; частіше — лише поки щось зламано;
  * Supervisor (чи працює додаток) питаємо тільки тоді, коли ланка вже зламана: щоб назвати причину.
У порт координатора не під'єднуємось ніколи: він приймає одного клієнта, і друге з'єднання порушило б мережу.

Ланка, що залежить від зламаної, показується як «чекає», а не як ще одна проблема. Проблемою ланка стає, коли
збій протримався CONFIRM_SEC, і перестає нею бути після CLEAR_SEC гаразд. Нічого не перезапускає й не міняє.
"""
from __future__ import annotations
import json
import threading
import time
import urllib.parse
import urllib.request

from . import paths
from .engines.base import Engine
from .home import link

GROUP, GROUP_TITLE = "radio", "Zigbee, Thread і MQTT"
TICK = 60
SLOW = 300                    # с між запитами до хаба й OTBR, поки все гаразд
SYNC_EVERY = 900              # с між звірками «брокер ↔ Home Assistant»
CONFIRM_SEC, CLEAR_SEC = 110, 50      # з тактом 60 с — третій такт поспіль і другий такт гаразд
LOOP_WAIT = 5
DESYNC_MIN = 3                # стільки пристроїв, живих у брокері й недоступних у HA, — уже розсинхрон
_STATE = paths.STATE / "radio.json"
# Ланка, чий добрий стан означає, що проблему справді знято (коли рядки мають різні id).
_HEALTHY = {"mqtt:flow": "mqtt:broker", "zigbee:silent": "zigbee:net", "zigbee:desync": "zigbee:bridge"}
_THREAD = {0: "disabled", 1: "detached", 2: "child", 3: "router", 4: "leader"}
# Пристрої MQTT, у яких недоступні ВСІ сутності. Рахує сам Home Assistant, відповідь — лише назви.
_TPL = ("{% set ns = namespace(up=[], all=[]) %}{% for e in integration_entities('mqtt') %}{% set d = device_id(e) %}"
        "{% if d %}{% set ns.all = ns.all + [d] %}{% if states(e) != 'unavailable' %}{% set ns.up = ns.up + [d] %}{% endif %}"
        "{% endif %}{% endfor %}{% set up = ns.up | unique | list %}"
        "{{ ns.all | unique | reject('in', up) | map('device_attr', 'name') | list | tojson }}")


def _http(url: str, timeout: float = 6):
    with urllib.request.urlopen(url, timeout=timeout) as r:      # локальна мережа, без токенів
        return json.loads(r.read())


def _addon_states() -> dict | None:
    """slug → state з Supervisor; None — не дізнались (немає Supervisor або HA не відповідає)."""
    if not link.configured() or not link.supervisor():
        return None
    try:
        res = link.ws({"type": "supervisor/api", "endpoint": "/addons", "method": "get"}, timeout=10)[0]
        return {a["slug"]: a.get("state") for a in res.get("addons") or []}
    except Exception:                    # noqa: BLE001 — причину просто не назвемо
        return None


def _otbr_url() -> str | None:
    """Адреса OTBR з інтеграції Home Assistant; "" — інтеграції немає; None — не дізнались."""
    try:
        info = link.ws({"type": "otbr/info"}, timeout=10)[0]
        return next((v["url"].rstrip("/") for v in (info or {}).values() if v.get("url")), "")
    except Exception as e:               # noqa: BLE001
        return "" if any(x in str(e).lower() for x in ("unknown_command", "unknown command", "not_loaded")) else None


def _ha_dead() -> list[str]:
    r = link.request("POST", "/api/template", {"template": _TPL}, timeout=20)
    return [x for x in (json.loads(r) if isinstance(r, str) else r) if x]


def _span(sec: float) -> str:
    m = int(sec // 60)
    return f"{m} хв" if m < 120 else f"{m // 60} год" if m < 2880 else f"{m // 1440} дн."


class RadioWatch(Engine):
    name = "radio"

    def __init__(self, facade, log, http=_http, addons=_addon_states, otbr_url=_otbr_url, ha_dead=_ha_dead,
                 now=time.time, state=_STATE):
        super().__init__(facade, log, TICK)
        self._http, self._addons_fn, self._otbr_fn, self._dead_fn, self._now = http, addons, otbr_url, ha_dead, now
        self._state_path = state
        self.mqtt = None                          # MqttAdapter — ставить ядро
        self.devices = None                       # DeviceHealth (AH-208) — ставить ядро: ті самі повідомлення, інший висновок
        self.base = "zigbee2mqtt"
        self._lock = threading.Lock()
        self._echo = threading.Event()
        self._nonce = ""
        self.loop = {"ok_at": None, "ms": None, "misses": 0}
        self.bridge: dict = {"state": None}
        self.health: dict = {}                    # at, total, devices, per_min
        self.avail: dict[str, bool] = {}
        self.hub: dict = {"at": 0.0, "fails": 0, "data": None}
        self.otbr: dict = {"at": 0.0, "fails": 0, "data": None, "asked": 0.0}
        self.sync: dict = {"at": 0.0, "lost": [], "seen": set()}
        self.addons: dict | None = None
        self._bad_since: dict[str, float] = {}
        self._good_since: dict[str, float] = {}
        self.confirmed: dict[str, str] = {}       # ключ проблеми → текст (те, про що каже вартовий)
        self.links: list[dict] = []
        self._no_bridge = 0
        try:                                      # що в цьому домі взагалі є: щоб після перезапуску помітити відсутність
            self.known = json.loads(state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}

    def _know(self, **kv) -> None:
        if any(self.known.get(k) != v for k, v in kv.items()):
            self.known.update(kv)
            try:
                self._state_path.parent.mkdir(parents=True, exist_ok=True)
                self._state_path.write_text(json.dumps(self.known), encoding="utf-8")
            except OSError as e:
                self.log.warning("ланцюг MQTT/Zigbee: стан не записано: %r", e)

    # ---- MQTT: викликає адаптер зі свого потоку ----
    def topics(self) -> list[str]:
        b = f"{self.base}/bridge"
        return [self.mqtt.t_loop, f"{b}/state", f"{b}/info", f"{b}/health", f"{self.base}/+/availability",
                *([f"{self.base}/+"] if self.devices is not None else [])]      # повідомлення пристроїв: брокер їх і так отримує, міст нічого додаткового не робить

    def on_message(self, topic: str, payload: bytes) -> bool:
        """True — повідомлення наше."""
        if topic == self.mqtt.t_loop:
            if payload.decode("utf-8", "replace") == self._nonce:
                self._echo.set()
            return True
        if not topic.startswith(self.base + "/"):
            return False
        try:
            if topic.endswith("/availability"):
                name = topic[len(self.base) + 1:-len("/availability")]
                with self._lock:
                    if payload:
                        self.avail[name] = self._state_of(payload) == "online"
                    else:                          # порожнє retained — пристрій прибрано
                        self.avail.pop(name, None)
            elif topic.endswith("/bridge/state"):
                st = self._state_of(payload)
                if st == "online" and self.bridge["state"] != "online":
                    self.bridge["online_at"] = self._now()
                self.bridge = {**self.bridge, "state": st}
                self._know(z2m=True)
            elif topic.endswith("/bridge/info"):
                d = json.loads(payload)
                conf = d.get("config") or {}
                port = str((conf.get("serial") or {}).get("port") or "")
                host = urllib.parse.urlsplit(port).hostname if port.startswith("tcp://") else None
                self.bridge = {**self.bridge, "version": d.get("version"),
                               "health_min": float((conf.get("health") or {}).get("interval") or 10),
                               "health_reset": (conf.get("health") or {}).get("reset_on_check") is True}
                if host != self.known.get("host"):
                    self.known.pop("hub", None)      # інша адреса — ще не знаємо, чи це SLZB
                    self._know(host=host)
            elif topic.endswith("/bridge/health"):
                report = json.loads(payload)
                self._on_health(report)
                if self.devices is not None:
                    self.devices.on_health(report, self.bridge.get("health_min", 10) * 60, bool(self.bridge.get("health_reset")))
            elif self.devices is not None and "/" not in topic[len(self.base) + 1:]:
                self.devices.on_payload(topic[len(self.base) + 1:], payload)
        except (ValueError, AttributeError, TypeError) as e:
            self.log.info("ланцюг MQTT/Zigbee: незрозуміле повідомлення %s: %r", topic, e)
        return True

    @staticmethod
    def _state_of(payload: bytes) -> str:
        s = payload.decode("utf-8", "replace").strip()
        return str(json.loads(s).get("state")) if s.startswith("{") else s

    def _on_health(self, d: dict) -> None:
        at = float(d["response_time"]) / 1000
        devs = d.get("devices") or {}
        total = sum(int(x.get("messages") or 0) for x in devs.values())
        prev = self.health
        if prev and at <= prev["at"]:              # повтор retained після перепід'єднання
            return
        up = float((d.get("process") or {}).get("uptime_sec") or 0)
        delta = span = None
        if prev:
            restarted = total < prev["total"] or up < at - prev["at"]
            delta, span = (total, min(up, at - prev["at"])) if restarted else (total - prev["total"], at - prev["at"])
        self.health = {"at": at, "total": total, "devices": len(devs), "delta": delta, "span": span}

    # ---- опитування ----
    def _ping(self) -> None:
        if not self.mqtt.connected:
            return
        self._echo.clear()
        self._nonce = f"{self._now():.3f}"
        t0 = time.perf_counter()
        if self.mqtt.publish_loop(self._nonce) and self._echo.wait(LOOP_WAIT):
            self.loop = {"ok_at": self._now(), "ms": round((time.perf_counter() - t0) * 1000), "misses": 0}
        else:
            self.loop = {**self.loop, "misses": self.loop["misses"] + 1}

    def _poll_hub(self, now: float, urgent: bool) -> None:
        host = self.known.get("host")
        if not host or self.known.get("hub") is False or (not urgent and not self.hub["fails"] and now - self.hub["at"] < SLOW):
            return
        try:
            d = self._http(f"http://{host}/ha_sensors")["Sensors"]
            old = (self.hub["data"] or {}).get("uptime")
            self.hub = {"at": now, "fails": 0, "data": d,
                        "restarted": now - d["uptime"] if old and d.get("uptime", old) < old else self.hub.get("restarted")}
            self._know(hub=True)
        except (KeyError, TypeError, ValueError) as e:       # за адресою не SLZB — далі не питаємо
            if not self.known.get("hub"):
                self._know(hub=False)
            self.log.info("ланцюг MQTT/Zigbee: відповідь %s не схожа на SLZB: %r", host, e)
        except OSError as e:
            if not self.known.get("hub") and "404" in str(e):
                self._know(hub=False)
                return
            self.hub = {**self.hub, "at": now, "fails": self.hub["fails"] + 1}

    def _poll_otbr(self, now: float, urgent: bool) -> None:
        if now - self.otbr["asked"] > (3600 if self.known.get("otbr") else 6 * 3600) or not self.otbr["asked"]:
            url = self._otbr_fn()
            self.otbr["asked"] = now if url is not None else now - 5.8 * 3600      # не дізнались — спитати за ~10 хв
            if url is not None:
                self._know(otbr=url)
        url = self.known.get("otbr")
        if not url or (not urgent and not self.otbr["fails"] and now - self.otbr["at"] < SLOW):
            return
        try:
            d = self._http(f"{url}/node")
            self.otbr.update(at=now, fails=0, data={"state": d.get("State"), "routers": d.get("NumOfRouter")})
            self._know(otbr_direct=True)
        except (OSError, ValueError, AttributeError):
            self.otbr.update(at=now, fails=self.otbr["fails"] + 1)

    def _poll_sync(self, now: float) -> None:
        with self._lock:
            alive = {k for k, v in self.avail.items() if v}
        if not alive or not self.mqtt.connected or self.bridge["state"] != "online" or (self._dead_fn is _ha_dead and not link.configured()):
            return
        if now - self.sync["at"] < (TICK if self.sync["seen"] else SYNC_EVERY):
            return
        try:
            dead = {d for d in self._dead_fn() if d in alive}
        except Exception as e:                       # noqa: BLE001 — HA перезапускається: про це каже вартовий
            self.log.info("ланцюг MQTT/Zigbee: звірка з Home Assistant не вдалась: %r", e)
            return
        # Лише ті, що недоступні у двох звірках поспіль: інакше це звичайне оновлення доступності.
        self.sync = {"at": now, "lost": sorted(dead & self.sync["seen"]), "seen": dead}

    # ---- висновок ----
    def _addon(self, part: str) -> str | None:
        return next((s for k, s in (self.addons or {}).items() if k == part or k.endswith("_" + part)), None)

    def evaluate(self, now: float) -> list[dict]:
        """Ланки за порядком залежності: id, state (ok | warn | unknown), title, detail; blocked — чекає на іншу."""
        out: list[dict] = []

        def add(id, state, title, detail="", blocked=False):
            out.append({"id": id, "state": state, "title": title, "detail": detail, "blocked": blocked})
            return state == "ok"

        m = self.mqtt
        broker = m.connected
        if not broker:
            st = self._addon("mosquitto")
            text = (f"Брокер MQTT відмовляє у вході: {m.refused}" if m.refused else
                    "Брокер MQTT зупинено: додаток Mosquitto не працює" if st and st != "started" else
                    "Брокер MQTT не приймає з'єднань, хоча його додаток працює" if st else
                    "Брокер MQTT недоступний")
            add("mqtt:broker", "warn", text, "Zigbee2MQTT і всі пристрої MQTT залежать від брокера")
        elif self.loop["misses"] >= 2:
            broker = add("mqtt:flow", "warn", "Брокер MQTT приймає з'єднання, але повідомлення не ходять",
                         f"контрольне повідомлення не повернулось {self.loop['misses']} рази поспіль")
        else:
            add("mqtt:broker", "ok", "Брокер MQTT працює",
                f"повідомлення проходить за {self.loop['ms']} мс" if self.loop["ms"] is not None else "")

        s = self.hub["data"] or {}
        z2m, bridge = self.known.get("z2m"), self.bridge["state"]
        hub = True
        if self.known.get("hub"):
            zig_ok = self.mqtt.connected and bridge == "online"
            if self.hub["fails"] and not zig_ok:         # хаб мовчить і Zigbee стоїть — одного разу досить
                hub = add("radio:hub", "warn", f"Радіохаб SLZB не відповідає ({self.known['host']})",
                          "від нього залежать і Zigbee, і Thread: перевірте живлення (PoE) та мережу")
            elif self.hub["fails"] >= 2:
                add("radio:hub", "unknown", "Радіохаб SLZB не відповідає на запити, але Zigbee працює",
                    "зависла лише його вебсторінка або мережа до цього комп'ютера")
            elif s:
                parts = [f"працює {_span(s.get('uptime') or 0)}", f"{float(s.get('esp32_temp') or 0):.0f} °C"]
                if self.hub.get("restarted") and now - self.hub["restarted"] < 86400:
                    parts.append(time.strftime("перезапустився о %H:%M", time.localtime(self.hub["restarted"])))
                add("radio:hub", "ok", "Радіохаб SLZB на зв'язку", ", ".join(parts))

        if z2m:
            online = False
            if not broker:
                add("zigbee:bridge", "unknown", "Zigbee2MQTT: чекає на брокера MQTT", blocked=True)
            elif bridge is None:
                add("zigbee:bridge", "unknown", "Zigbee2MQTT: стан ще не отримано")
            elif bridge == "online":
                v = self.bridge.get("version")
                online = add("zigbee:bridge", "ok", "Zigbee2MQTT працює", f"версія {v}" if v else "")
            elif not hub:
                add("zigbee:bridge", "unknown", "Zigbee2MQTT: чекає на радіохаб", blocked=True)
            else:
                st = self._addon("zigbee2mqtt")
                idle = s and not self.hub["fails"] and not (s.get("socket_uptime") or s.get("socket2_uptime"))
                text = ("Zigbee2MQTT зупинено: додаток не працює" if st and st != "started" else
                        "Zigbee2MQTT не під'єднано до координатора" if idle else
                        "Zigbee2MQTT працює, але мережу Zigbee не піднято" if st else "Zigbee2MQTT не на зв'язку")
                add("zigbee:bridge", "warn", text, "координатор відповідає" if s and hub else "")
            if online:
                self._network(add, now)

        if self.known.get("otbr"):
            d = self.otbr["data"] or {}
            st = d.get("state")
            role = _THREAD.get(st, str(st or "")).lower()
            if not hub:
                add("thread:otbr", "unknown", "Thread: чекає на радіохаб", blocked=True)
            elif self.otbr["fails"] >= 2 and self.known.get("otbr_direct"):
                add("thread:otbr", "warn", "Прикордонний маршрутизатор Thread не відповідає",
                    "радіохаб працює, але служба Thread на ньому стоїть" if s else "")
            elif role in ("disabled", "detached"):
                add("thread:otbr", "warn", "Прикордонний маршрутизатор Thread працює, але мережі Thread немає",
                    "радіо не приєднане до мережі: пристрої Matter через Thread недоступні")
            elif role:
                n = d.get("routers")
                add("thread:otbr", "ok", "Мережа Thread працює", f"маршрутизаторів: {n}" if n is not None else "")
        return out

    def _network(self, add, now: float) -> None:
        h = self.health
        with self._lock:
            off = sorted(k for k, v in self.avail.items() if not v)
        period = self.bridge.get("health_min", 10) * 60
        quiet = now - max(h.get("at", 0), self.bridge.get("online_at", 0))      # після перезапуску моста звіт ще попереду
        if not h:
            pass
        elif quiet > 2.5 * period + 60:
            add("zigbee:silent", "warn", f"Zigbee2MQTT не звітує про стан уже {_span(quiet)}",
                "міст вважається online, але міг зависнути")
        elif h["delta"] == 0 and h["devices"] >= 5 and h["span"] >= 0.8 * period:
            add("zigbee:silent", "warn", f"Мережа Zigbee мовчить: за {_span(h['span'])} жодного повідомлення",
                "міст online, але пристрої нічого не надсилають: перевірте координатор і радіозавади")
        else:
            parts = [f"пристроїв: {h['devices']}"]
            if h["delta"] is not None and h["span"]:
                parts.append(f"{h['delta'] / h['span'] * 60:.0f} повідомлень/хв")
            if off:
                parts.append(f"не на зв'язку: {', '.join(off[:3])}" + (f" та ще {len(off) - 3}" if len(off) > 3 else ""))
            add("zigbee:net", "ok", "Мережа Zigbee жива", ", ".join(parts))
        lost = self.sync["lost"]
        if len(lost) >= DESYNC_MIN:
            add("zigbee:desync", "warn", f"Home Assistant не бачить пристроїв, які в мережі Zigbee на зв'язку: {len(lost)}",
                f"{', '.join(lost[:3])}… Допомагає перезавантаження інтеграції MQTT у Home Assistant")

    def _confirm(self, links: list[dict], now: float) -> bool:
        """Оновити перелік підтверджених проблем; True — він змінився."""
        bad = {x["id"]: x["title"] for x in links if x["state"] == "warn"}
        fine = {x["id"] for x in links if x["state"] == "ok" or (x["state"] == "unknown" and not x["blocked"])}
        if "mqtt:flow" in bad:
            fine.add("mqtt:broker")              # з'єднання є — це вже інша ланка
        before = set(self.confirmed)
        for k, title in bad.items():
            self._good_since.pop(k, None)
            since = self._bad_since.setdefault(k, now)
            if k in self.confirmed or now - since >= CONFIRM_SEC:
                self.confirmed.setdefault(k, title)      # текст не міняти щотакту: вартовий показує перший діагноз
        for k in list(self._bad_since):
            if k not in bad:
                del self._bad_since[k]
        for k in list(self.confirmed):
            if k in bad:
                self.confirmed[k] = bad[k]
            elif _HEALTHY.get(k, k) not in fine:      # ланку зараз не перевірити (чекає на іншу): «відновлено» не казати
                self._good_since.pop(k, None)
            elif now - self._good_since.setdefault(k, now) >= CLEAR_SEC:
                del self.confirmed[k]
                self._good_since.pop(k, None)
        return set(self.confirmed) != before

    def tick(self) -> dict:
        if self.mqtt is None or not self.mqtt.enabled:
            return {"links": [], "problems": {}}
        now = self._now()
        self._ping()
        broken = any(x["state"] == "warn" for x in self.links)
        self._poll_hub(now, broken or (self.known.get("z2m") and self.bridge["state"] != "online"))
        self._poll_otbr(now, broken)
        self._poll_sync(now)
        # Міст публікує стан retained: брокер на зв'язку, а стану немає — Zigbee2MQTT з дому прибрали.
        self._no_bridge = self._no_bridge + 1 if self.mqtt.connected and not self.loop["misses"] and self.bridge["state"] is None else 0
        if self._no_bridge >= 3 and self.known.get("z2m"):
            self._know(z2m=False)
        links = self.evaluate(now)
        if any(x["id"] in ("mqtt:broker", "zigbee:bridge") and x["state"] == "warn" for x in links):
            self.addons = self._addons_fn()       # назвати причину: додаток стоїть чи працює, але не відповідає
            links = self.evaluate(now)
        else:
            self.addons = None
        self.links = links
        if self._confirm(links, now):
            self.log.info("ланцюг MQTT/Zigbee/Thread: %s", "; ".join(self.confirmed.values()) or "усе гаразд")
            self.facade.run_engine_now("watchdog")          # не чекати чверть години на черговий обхід
        return {"links": links, "problems": dict(self.confirmed), "loop_ms": self.loop["ms"], "health": dict(self.health),
                "offline": sum(1 for v in list(self.avail.values()) if not v)}


CHECKS = (
    ("mqtt", "Брокер MQTT", ("mqtt:",), "Брокер MQTT працює",
     "Чи приймає брокер з'єднання і чи справді проходять повідомлення (власне контрольне раз на хвилину)."),
    ("zigbee", "Zigbee", ("radio:", "zigbee:"), "Мережа Zigbee працює",
     "Радіохаб, Zigbee2MQTT, чи шлють пристрої дані і чи бачить їх Home Assistant. Називає першу зламану ланку."),
    ("thread", "Thread", ("thread:",), "Мережа Thread працює",
     "Прикордонний маршрутизатор Thread: чи відповідає і чи сформована мережа."),
)


def register(reg, watch: RadioWatch) -> None:
    """Перевірки вартового поверх двигуна: сам вартовий нічого не опитує, лише бере готовий висновок."""
    from .checks import Check
    for cid, title, prefixes, ok_text, summary in CHECKS:
        def run(_wd, _mem, _auth, p=prefixes):
            return [(k, t) for k, t in watch.confirmed.items() if k.startswith(p)]

        def rows(p=prefixes):
            return [x for x in watch.links if x["id"].startswith(p)]
        reg.register(Check(cid, title, GROUP, prefixes, ok_text, run, summary, rows))
