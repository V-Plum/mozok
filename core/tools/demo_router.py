"""Вигаданий роутер для демо-режиму (AH-284): сторінка «Мережа» має що показати й на чому спробувати зміни.

Відповідає договору routers.Router, але нікуди не ходить: мережа живе в пам'яті демо-ядра, і зміни (канал, потужність,
живлення порту, закріплення клієнта, перезапуск точки) діють лише в ній. Адреси — з діапазонів для прикладів.
"""
from __future__ import annotations
import os
import threading
import time

from aihome_cc.routers.base import Router, RouterError

NAME = {"uk": "Демо-мережа", "en": "Demo network"}
DOWN = 25                                 # с — стільки «перезапускається» пристрій


def _mac(n: int) -> str:
    return f"00:00:5e:00:53:{n:02x}"      # діапазон MAC-адрес для документації


GW, SW, AP1, AP2 = (_mac(n) for n in (1, 2, 3, 4))
CAMERA, DOOR, SENSOR = _mac(16), _mac(17), _mac(18)

# (номер, назва, name, точка чи комутатор, діапазон або порт, сигнал, виробник)
CLIENTS = [(16, "Камера подвір'я", "Yard camera", SW, "3", None), (17, "Хаб замка", "Lock hub", SW, "4", None), (19, "Сервер дому", "Home server", SW, "2", None),
           (20, "Телевізор", "TV", AP1, "5", -52), (18, "Датчик у гаражі", "Garage sensor", AP2, "2.4", -79), (21, "Пилосос", "Vacuum cleaner", AP1, "2.4", -61),
           (22, "Ноутбук", "Laptop", AP1, "6", -48), (23, "Колонка на кухні", "Kitchen speaker", AP1, "5", -57), (24, "Принтер", "Printer", AP2, "2.4", -66),
           (25, "Планшет", "Tablet", AP2, "5", -59)]


CHILDREN = {SW: (SW, AP1, AP2), AP1: (AP1,), AP2: (AP2,)}     # що зникає разом із пристроєм: комутатор живить обидві точки
POWER = {"low": 8, "medium": 14, "high": 20}


class _NoWire:
    """Замість з'єднання з роутером: у демо жоден запит не має вийти в справжню мережу, хоч яку адресу введуть."""
    pin = "ca"

    def learn(self) -> str:
        return self.pin

    def send(self, *_a, **_kw):
        raise RouterError("Демо-роутер нікуди не ходить.")


class DemoRouter(Router):
    id = "demo"
    title = "Demo"
    fields = ("password",)
    caps = frozenset({"radios", "ports", "wan", "events", "client_reconnect", "client_pin", "radio_set", "port_cycle", "device_restart"})

    def __init__(self, url, user, password, pin=None, options=None, now=time.time):
        super().__init__(url, user, password, pin, options)
        self.http = _NoWire()
        self._now, self._lang, self._born = now, os.environ.get("MOZOK_DEMO_LANG", "uk"), now()
        self._mutex = threading.Lock()
        self._log: list[dict] = []         # події після запуску: перезапуски
        self._down: dict[str, float] = {}  # пристрій → коли повернеться
        self._since: dict[str, float] = {SENSOR: self._born - 2.2 * 3600 + 40, _mac(20): self._born - 6.9 * 3600}  # клієнт → коли під'єднався; збігається з events()
        self._pins: dict[str, str] = {SENSOR: AP2}
        self._radio = {AP1: [self._r("2.4", 1, 20, 17, "medium", None, 34), self._r("5", 44, 80, 23, "high", None, 12), self._r("6", 37, 160, 23, "high", None, 3)],
                       AP2: [self._r("2.4", 11, 20, 14, "medium", -80, 58), self._r("5", 100, 80, 20, "medium", None, 9)]}

    @staticmethod
    def _r(band, channel, width, power, mode, low, busy) -> dict:
        return {"band": band, "channel": channel, "width": width, "power": power, "power_mode": mode, "min_signal": low, "busy": busy}

    def _t(self, uk: str, en: str) -> str:
        return en if self._lang == "en" else uk

    def _names(self) -> dict[str, str]:
        t = self._t
        return {GW: t("Шлюз", "Gateway"), SW: t("Комутатор", "Switch"), AP1: t("Точка: вітальня", "Living room AP"), AP2: t("Точка: гараж", "Garage AP")}

    def probe(self) -> dict:
        return {"name": NAME.get(self._lang, NAME["uk"]), "model": "Demo", "version": "1.0"}

    def snapshot(self) -> dict:
        with self._mutex:
            now, names = self._now(), self._names()
            gone = {d for d, back in self._down.items() if back > now}
            clients, away = [], []
            for n, uk, en, dev, where, signal in CLIENTS:
                m, wired = _mac(n), dev == SW
                dev = dev if wired else self._pins.get(m, dev)
                where = self._band(dev, where)
                radio = None if wired else next(r for r in self._radio[dev] if r["band"] == where)
                if dev in gone:
                    away.append({"id": m, "name": self._t(uk, en), "pinned": self._pins.get(m)})
                    continue
                clients.append({"id": m, "name": self._t(uk, en), "ip": f"192.168.1.{n + 10}", "wired": wired, "device": dev, "port": where if wired else None, "band": None if wired else where,
                                "channel": radio and radio["channel"], "signal": signal, "uptime": max(0, int(now - self._since.get(m, self._born - 3600 * (n - 9)))), "tx": 1000 if wired else 86 if where == "2.4" else 780,
                                "rx": 1000 if wired else 72 if where == "2.4" else 650, "retries": None if wired else 14 if m == SENSOR else 3, "pinned": self._pins.get(m), "network": "Home",
                                "ssid": None if wired else "Demo Wi-Fi", "vendor": "", "blocked": False})
            up = lambda d, days: int(max(0, now - self._down[d])) if d in self._down else int(now - self._born + days * 86400)   # noqa: E731

            def device(d, kind, model, days, uplink, cpu, mem, **kw):
                return {"id": d, "name": names[d], "kind": kind, "model": model, "ip": f"192.168.1.{int(d[-2:], 16)}", "state": "offline" if d in gone else "online", "uptime": 0 if d in gone else up(d, days),
                        "version": "1.0", "update": None, "clients": sum(c["device"] == d for c in clients), "cpu": cpu, "memory": mem, "uplink": uplink, "radios": [], "ports": [], **kw}

            def port(n, name, poe=False, watts=None, peer=None, speed=1000):
                live = peer is not None and not {peer, SW} & gone
                watts = watts if live else None
                return {"id": str(n), "name": name, "up": live, "speed": speed if live else None, "poe": poe, "poe_on": poe, "watts": watts, "errors": 0, "peer": peer}
            on = lambda ap: [{**r, "clients": sum(c["device"] == ap and c["band"] == r["band"] for c in clients)} for r in self._radio[ap]]   # noqa: E731
            return {"devices": [device(GW, "gateway", "Demo Gateway", 41, None, 12, 38),
                                device(SW, "switch", "Demo Switch 8", 41, {"device": GW, "port": "1", "speed": 1000}, 6, 24, ports=[
                                    port(1, names[GW], peer=GW), port(2, self._t("Сервер дому", "Home server"), peer=_mac(19)), port(3, self._t("Камера", "Camera"), True, 4.6, CAMERA, 100),
                                    port(4, self._t("Хаб замка", "Lock hub"), True, 1.9, DOOR, 100), port(5, names[AP1], True, 9.8, AP1), port(6, names[AP2], True, 7.1, AP2),
                                    port(7, "Port 7", True), port(8, "Port 8")]),
                                device(AP1, "ap", "Demo AP", 41, {"device": SW, "port": "5", "speed": 1000}, 9, 41, radios=on(AP1)),
                                device(AP2, "ap", "Demo AP", 12, {"device": SW, "port": "6", "speed": 1000}, 7, 39, radios=on(AP2))],
                    "clients": clients, "known": [{"id": _mac(30), "name": self._t("Старий планшет", "Old tablet"), "pinned": None}, *away], "forwards": [],
                    "wan": [{"id": "wan", "name": self._t("Оптика", "Fibre"), "up": True, "ip": "203.0.113.7", "latency": 9, "availability": 100, "speed": 1000}]}

    def events(self, hours: float, client: str | None = None, kinds: tuple | None = None) -> list[dict]:
        """Датчик у гаражі відпадає за слабкий сигнал (на ньому видно розбір обривів), телевізор раз перемикнувся."""
        names, out = self._names(), [dict(e) for e in self._log if e["at"] <= self._now()]

        def add(at, kind, who, name, dev, **kw):
            out.append({"at": at, "kind": kind, "client": who, "name": name, "device": dev, "device_name": names.get(dev), "to": None, "to_name": None, "signal": None, "band": None, "lasted": None, "text": "", **kw})
        sensor, tv = self._t("Датчик у гаражі", "Garage sensor"), self._t("Телевізор", "TV")
        for h, sig, lasted in ((2.2, -82, 12200), (5.6, -81, 13640), (9.4, -83, 24080), (16.1, -81, 53600), (31, -82, 51000)):
            at = self._born - h * 3600
            add(at + 40, "connected", SENSOR, sensor, AP2, signal=-79, band="2.4")
            add(at, "disconnected", SENSOR, sensor, AP2, signal=sig, band="2.4", lasted=lasted)
        add(self._born - 7 * 3600, "disconnected", _mac(20), tv, AP1, signal=-53, band="5", lasted=15000)
        add(self._born - 6.9 * 3600, "connected", _mac(20), tv, AP1, signal=-52, band="5")
        since = self._now() - hours * 3600
        return sorted((e for e in out if e["at"] >= since and (not client or e["client"] == client) and (not kinds or e["kind"] in kinds)), key=lambda e: -e["at"])

    def client_reconnect(self, client: str) -> None:
        with self._mutex:
            self._since[client] = self._now()

    def client_pin(self, client: str, device: str | None) -> None:
        with self._mutex:
            if device:
                self._pins[client] = device
            else:
                self._pins.pop(client, None)
            self._since[client] = self._now()

    def radio_set(self, device: str, band: str, change: dict) -> dict:
        with self._mutex:
            r = next((r for r in self._radio.get(device, []) if r["band"] == band), None)
            if r is None:
                raise RouterError("Такого радіо немає.")
            old = dict(r)
            r.update(change)
            r["power"] = POWER.get(change.get("power_mode"), r["power"])
            return old

    def _band(self, dev: str, band: str) -> str:
        """Діапазон клієнта на цій точці: де немає 6 ГГц, він перейде на 5."""
        return band if dev == SW or any(r["band"] == band for r in self._radio[dev]) else "5"

    def _restart(self, device: str) -> None:
        """Пристрій і все, що від нього залежить, зникають на DOWN секунд; клієнти повертаються разом із ним."""
        now, back, names = self._now(), self._now() + DOWN, self._names()
        for d in CHILDREN[device]:
            if self._down.get(d, 0) > now:             # уже перезапускається: повернеться пізніше, разом зі своїми клієнтами
                for e in self._log:
                    if e["device"] == d and e["at"] == self._down[d]:
                        e["at"] = back
                        if self._pins.get(e["client"], d) == d:      # кого тим часом закріпили за іншою точкою, той уже там
                            self._since[e["client"]] = back
                self._down[d] = back
                continue
            for n, uk, en, dev, where, signal in CLIENTS:
                m = _mac(n)
                dev = dev if dev == SW else self._pins.get(m, dev)
                if dev != d:
                    continue
                for at, kind, lasted in ((now, "disconnected", max(0, int(now - self._since.get(m, self._born - 3600 * (n - 9))))), (back, "connected", None)):
                    self._log.append({"at": at, "kind": kind, "client": m, "name": self._t(uk, en), "device": d, "device_name": names[d], "to": None, "to_name": None, "signal": signal,
                                      "band": None if d == SW else self._band(d, where), "lasted": lasted, "text": ""})
                self._since[m] = back
            self._down[d] = back
        del self._log[:-500]

    def port_cycle(self, device: str, port: str) -> None:
        with self._mutex:
            fed = {"3": CAMERA, "4": DOOR, "5": AP1, "6": AP2}.get(port)
            if fed in CHILDREN:
                self._restart(fed)
            elif fed:
                self._since[fed] = self._now()

    def device_restart(self, device: str) -> None:
        if device not in CHILDREN:
            raise RouterError("Шлюз у демо не перезапускається.")
        with self._mutex:
            self._restart(device)


def install() -> None:
    """У демо-ядрі інших роутерів немає: справжній пароль туди не введуть, а шлюз комп'ютера ніхто не шукає."""
    from aihome_cc import default_gateway, routers
    routers.TYPES.clear()
    routers.register(DemoRouter)
    default_gateway.gateways = lambda: []
