"""Чому пристрій відпадає або повільний: пошук за назвою, розбір журналу й висновки з доказами (AH-181)."""
from __future__ import annotations
import datetime
import statistics

from .network_error import NetError, _no

WEAK = {"2.4": -78, "5": -75, "6": -75}
BUSY = 60


def _clock(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def _random_mac(m: str) -> bool:
    return len(m) > 1 and m[1] in "26ae"        # телефони й ноутбуки ховаються за випадковою адресою


def _cut(e: dict, limit: int | None) -> bool:
    return limit is not None and e.get("signal") is not None and e["signal"] <= limit


def _beat(drops: list[dict]) -> tuple[int, int] | None:
    """Обриви через рівні проміжки (щонайменше 4 поспіль): (скільки, хвилин)."""
    at = [e["at"] for e in reversed(drops)]
    best, i = None, 0
    while i < len(at) - 3:
        step, j = at[i + 1] - at[i], i + 1
        while j + 1 < len(at) and abs(at[j + 1] - at[j] - step) <= max(20, step * 0.06):
            j += 1
        if j - i >= 3 and 120 <= step <= 7200 and (best is None or j - i + 1 > best[0]):
            best = (j - i + 1, round(statistics.median(b - a for a, b in zip(at[i:j], at[i + 1:j + 1])) / 60))
        i = j if j - i >= 3 else i + 1
    return best


def _event(e: dict) -> dict:
    keep = {k: v for k, v in e.items() if k not in ("router", "device", "to", "at") and v not in (None, "")}
    return {"at": _clock(e["at"]), **keep}


class Diagnosed:
    """Частина Network: знайти пристрій чи клієнта й розібрати його обриви."""

    # ---- пошук за назвою ----
    def _pick(self, what: str, rows: list[tuple[dict, dict]], text: str) -> tuple[dict, dict]:
        q = text.strip().lower()
        exact = [x for x in rows if q in (x[1]["id"], str(x[1].get("ip")), x[1]["name"].lower())]
        hits = exact or [x for x in rows if q in x[1]["name"].lower()]
        if not hits:
            _no(f"{what} «{text}» у мережі не знайдено.")
        if len(hits) > 1:
            _no(f"Під «{text}» підходить кілька: " + ", ".join(f"{x[1]['name']} ({x[1]['id']})" for x in hits[:6]) + ". Вкажіть точніше або за MAC.")
        return hits[0]

    def _pick_client(self, text: str, offline: bool = True):
        rows = [(r, c) for r, s in self._all() for c in s["data"]["clients"]]
        try:
            return (*self._pick("Клієнта", rows, text), True)
        except NetError:
            if not offline:
                raise
            known = [(r, {"ip": None, **c}) for r, s in self._all() for c in s["data"].get("known") or []]
            if not known or any(text.strip().lower() in x[1]["name"].lower() for x in rows):
                raise
            return (*self._pick("Клієнта", known, text), False)

    def _pick_device(self, text: str) -> tuple[dict, dict]:
        return self._pick("Пристрою", [(r, d) for r, s in self._all() for d in s["data"]["devices"]], text)

    # ---- розбір ----
    def diagnose(self, text: str, days: float = 3) -> dict:
        rec, c, online = self._pick_client(text)
        data = self._snap[rec["id"]]["data"]
        devs = {d["id"]: d for d in data["devices"]}
        events = self._events(rec, days * 24, c["id"])
        drops = [e for e in events if e["kind"] == "disconnected"]
        roams = [e for e in events if e["kind"] == "roamed"]
        ap = devs.get(c.get("device") or c.get("pinned") or "")
        radio = next((r for r in (ap or {}).get("radios") or [] if r["band"] == c.get("band")), None)
        out: list[dict] = []

        def say(level, title, detail=""):
            out.append({"level": level, "title": title, "detail": detail})
        if not online:
            say("warn", "Зараз не під'єднаний", f"останнє відключення {_clock(drops[0]['at'])}" if drops else "")
        cut = [e for e in drops if _cut(e, self._limit_at(e["device"], e["band"], e["at"]))]
        if cut:
            say("cause", f"Точка сама відключає його за слабкий сигнал: {len(cut)} з {len(drops)}",
                "сигнал у ці моменти: " + ", ".join(f"{e['signal']} dBm" for e in cut[:6]) + ". Допоможе ближча точка, більша потужність або нижчий поріг на цьому радіо")
        beat = _beat(drops)
        if beat:
            say("cause", f"Обриви йдуть рівно кожні {beat[1]} хв: {beat[0]} поспіль",
                "так поводиться пристрій, що перезапускається сам, бо не бачить свого сервера. Причина не в мережі Wi-Fi")
        together = self._together(rec, drops, days)
        if together:
            say("cause", f"Разом із ним відпадали й інші клієнти тієї самої точки: {together} разів", "шукати треба в точці: живлення, кабель, перезапуск, оновлення")
        pin = c.get("pinned")
        if pin and pin in devs:
            if devs[pin]["state"] != "online":
                say("cause", f"Закріплений за точкою «{devs[pin]['name']}», а вона не на зв'язку", "на іншу точку він перейти не може")
            else:
                say("info", f"Закріплений за точкою «{devs[pin]['name']}»", "на іншу точку не перейде, навіть якщо ця чує його погано")
        if online and not c["wired"]:
            limit = (radio or {}).get("min_signal")
            sig = c.get("signal")
            if sig is not None and limit is not None and sig - limit <= 3:
                say("warn", f"Сигнал {sig} dBm, а точка відсікає слабших за {limit}", "невелике погіршення — і вона його відключить")
            elif sig is not None and sig <= WEAK.get(c.get("band"), -75):
                say("warn", f"Слабкий сигнал: {sig} dBm", "швидкість низька, можливі затримки")
            if radio and (radio.get("busy") or 0) >= BUSY:
                say("warn", f"Ефір точки зайнятий на {radio['busy']} %", f"діапазон {c['band']} ГГц, канал {radio['channel']}: передачам доводиться чекати")
            if (c.get("retries") or 0) >= 20:
                say("warn", f"Багато повторних передач: {c['retries']} %", "ознака завад або слабкого сигналу")
        if len(roams) >= 15 * days:
            pairs = {frozenset((e["device"], e["to"])) for e in roams}
            say("warn", f"Часто стрибає між точками: {len(roams)} разів за {days:g} дн.",
                "між двома сусідніми: їхні сигнали майже рівні" if len(pairs) <= 2 else "для телефона, що ходить домом, це звично")
        if online and c["wired"] and ap:
            p = next((p for p in ap.get("ports") or [] if p["id"] == c.get("port")), None)
            if p and p["up"] and (p.get("speed") or 1000) <= 10:
                say("info", f"Порт працює на {p['speed']} Мбіт/с", "для простих пристроїв це звично; інакше перевірте кабель")
            if p and p.get("errors", 0) > 1000:
                say("warn", f"На порту помилок: {p['errors']}", "лічильник від запуску комутатора; якщо росте — кабель або роз'єм")
        if not any(x["level"] in ("cause", "warn") for x in out):
            say("ok", "З боку мережі причини не видно", f"відключень за {days:g} дн.: {len(drops)}")
        mark = self._ignored().get(str(c["id"]).lower())
        if mark:                           # після висновків: позначка про звичні обриви не має заступати знайдену причину. Пояснення людини — лише в полі ignored
            say("info", "У Mozok позначено: звичні обриви цього пристрою — не проблема", "знайдених вище причин це не скасовує" if any(x["level"] in ("cause", "warn") for x in out) else "")
        c = {**c, "device_name": (ap or {}).get("name")}
        return {"client": c, "online": online, "ignored": mark, "radio": radio, "drops": len(drops), "roams": len(roams), "days": days, "findings": out,
                "events": [_event(e) for e in events[:40]], "own_log": "events" not in self._router(rec).caps}

    def _together(self, rec: dict, drops: list[dict], days: float) -> int:
        if not drops or len(drops) > 60:
            return 0
        rest = [e for e in self._events(rec, days * 24, None, ("disconnected",)) if e["client"] != drops[0]["client"]]
        n = 0
        for e in drops:
            near = {x["client"] for x in rest if abs(x["at"] - e["at"]) <= 60 and x["device"] == e["device"]}
            n += len(near) >= 3
        return n
