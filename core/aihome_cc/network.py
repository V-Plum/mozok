"""Мережа дому (AH-181): стан роутера й точок, хто де під'єднаний, чому пристрій відпадає, зміни зі схваленням.

Що за роутер — справа `routers/`: тут працюють лише зі знімком і можливостями з договору, тож розбір однаковий для
контролера й для простого домашнього роутера. Навантаження мале: знімок раз на 2 хв, журнал подій раз на 15 хв.

Пароль лежить у сховищі облікових даних Windows; ні агенти, ні інтерфейс його не отримують.
Зміни від агентів — лише запитом власнику. Перезапуск пристрою — тільки з вікна. Мережі, VLAN, правила фаєрвола,
доступ з інтернету, прошивки, двері Access і камери Protect звідси не змінюються взагалі.
Живлення порту не вмикають і не вимикають там, де може стояти замок, ворота чи сигналізація.
"""
from __future__ import annotations
import bisect
import json
import re
import threading
import time

from . import default_gateway, paths, routers
from .engines.base import Engine
from .routers import RouterAuth, RouterBusy, RouterCert, RouterError
from .network_error import NetError, _no
from .network_diagnose import Diagnosed, _cut, _random_mac
from .network_mcp import Tools

GROUP = "network"
TICK, EVENTS_EVERY = 120, 900
DOWN_SEC = 600                    # оновлення прошивки й перезапуск точки вкладаються; довше — проблема
BUSY_LONG = 12 * 3600               # скільки чужий сеанс у роутері ще не новина, с
_STATE = paths.STATE / "network.json"
MAX_IGNORED, MAX_COMMENT = 100, 300          # «не проблема»: скільки пристроїв і яке завдовжки пояснення
_SERVICE = "Mozok"
MAX_OWN = 3000                    # власний журнал для роутерів без журналу


def _keyring():
    import keyring
    return keyring


def _span(sec: float | None) -> str:
    m = int((sec or 0) // 60)
    return f"{m} хв" if m < 120 else f"{m // 60} год" if m < 2880 else f"{m // 1440} дн."


class Network(Diagnosed, Tools, Engine):
    name = "network"

    def __init__(self, facade, log, state=_STATE, keyring_fn=_keyring, now=time.time, types=None):
        super().__init__(facade, log, TICK)
        self._file, self._kr, self._now = state, keyring_fn, now
        self._types = types if types is not None else routers.TYPES
        self._lock = threading.RLock()
        self._live: dict[str, routers.Router] = {}
        self._snap: dict[str, dict] = {}          # id роутера → {at, data, error, fails}
        self._down: dict[tuple, float] = {}        # (роутер, що саме) → відколи
        self._trouble: list[dict] = []
        self._trouble_at = 0.0
        self.confirmed: dict[str, str] = {}
        self.links: list[dict] = []
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        self._radio_log: dict[str, list] = raw.get("radios") or {}      # «точка|діапазон» → [[час, поріг, потужність, канал]]
        self._own: list[dict] = raw.get("events") or []
        self._gone: dict[tuple, dict] = {}        # (роутер, клієнт)
        self._busy: dict[str, threading.RLock] = {}      # роутер питають по одному: такт рушія й сторінка порівняли б той самий погляд двічі

    # ---- під'єднані роутери ----
    def _records(self) -> list[dict]:
        return [r for r in self.facade.config.get("network.routers", []) or [] if isinstance(r, dict) and r.get("id")]

    def _here(self, rec: dict) -> bool:
        return any(r["id"] == rec["id"] for r in self._records())

    def configured(self) -> bool:
        return bool(self._records())

    def _secret(self, rid: str) -> str:
        try:
            return self._kr().get_password(_SERVICE, "router:" + rid) or ""
        except Exception:                         # noqa: BLE001
            return ""

    def _router(self, rec: dict) -> routers.Router:
        with self._lock:
            r = self._live.get(rec["id"])
            if r is None:
                cls = self._types.get(rec.get("type"))
                if cls is None:
                    raise RouterError("Цей вид роутера Mozok зараз не знає: можливо, плагін вимкнено.")
                password = self._secret(rec["id"])
                if not self._here(rec):           # прибрали, поки такт до нього дійшов: без пароля до нього не йдемо
                    raise RouterError("Цей роутер уже прибрано.")
                r = self._live[rec["id"]] = cls(rec["url"], rec.get("user") or "", password, pin=rec.get("pin"), options=rec.get("options"))
            return r

    def types(self) -> list[dict]:
        return [{"id": c.id, "title": c.title, "fields": list(c.fields), "labels": dict(c.labels), "hint": c.hint} for c in self._types.values()]

    def find(self) -> list[dict]:
        """Роутер цієї мережі: шлюз за замовчуванням, а чий він — питаємо кожен вид."""
        out = []
        for ip in default_gateway.gateways():
            for scheme in ("https", "http"):
                url = f"{scheme}://{ip}"
                hit = next((c.id for c in self._types.values() if _quiet(c.detect, url)), None)
                if hit:
                    out.append({"url": url, "type": hit})
                    break
            else:
                out.append({"url": "https://" + ip, "type": None})
        return out

    def connect(self, kind: str, url: str, user: str, password: str | None, rid: str | None = None) -> dict:
        """Перевірити й лише тоді зберегти. Без пароля — чинний, і лише на ту саму адресу."""
        cls = self._types.get(kind)
        if cls is None:
            _no("Оберіть вид роутера.")
        url = str(url or "").strip().rstrip("/")
        url = url if "://" in url else "https://" + url
        if not re.fullmatch(r"https?://[^\s/@]+", url):
            _no("Це не схоже на адресу роутера. Приклад: https://192.168.1.1")
        old = next((r for r in self._records() if r["id"] == rid), None) if rid else None
        if rid and old is None:
            _no("Такого роутера вже немає.")
        if not password:
            if old is None or old["url"] != url or old.get("type") != kind or ("user" in cls.fields and old.get("user") != user):
                _no("Введіть пароль роутера.")
            password = self._secret(rid)
        if any(r["url"] == url and r["id"] != rid for r in self._records()):
            _no("Цей роутер уже під'єднано.")
        try:
            probe = cls(url, user if "user" in cls.fields else "", password, options=(old or {}).get("options"))
            pin = probe.http.learn()
            info = probe.probe()
            probe.snapshot()                      # прав має вистачити й на читання, інакше під'єднання марне
        except OSError:
            raise NetError("За цією адресою ніхто не відповідає.") from None
        except RouterBusy:
            raise NetError("У роутер зараз увійшов хтось інший. Вийдіть з його сторінки й натисніть «Перевірити й під'єднати» ще раз.") from None
        except RouterError as e:
            raise NetError(str(e)) from None
        if rid is None:
            taken = {r["id"] for r in self._records()}
            rid = next(x for x in (kind if n == 1 else f"{kind}{n}" for n in range(1, 99)) if x not in taken)
        try:
            self._kr().set_password(_SERVICE, "router:" + rid, password)
        except Exception:                         # noqa: BLE001
            raise NetError("Не вдалося зберегти пароль у сховищі паролів.") from None
        rec = {**(old or {}), "id": rid, "type": kind, "url": url, "user": probe.user, "pin": pin, "name": info.get("name") or cls.title,
               "model": info.get("model") or "", "version": info.get("version") or ""}
        rows = [rec if r["id"] == rid else r for r in self._records()]
        self.facade.config.set("network.routers", rows if old else rows + [rec])
        with self._lock:
            self._live[rid] = probe
            self._clean(rid)
            self._trouble_at = 0.0
        self.request_run()
        return rec

    def forget(self, rid: str) -> str:
        rec = next((r for r in self._records() if r["id"] == rid), None)
        if rec is None:
            _no("Такого роутера вже немає.")
        self.facade.config.set("network.routers", [r for r in self._records() if r["id"] != rid])
        try:
            self._kr().delete_password(_SERVICE, "router:" + rid)
        except Exception:                         # noqa: BLE001
            pass
        with self._lock:
            self._live.pop(rid, None)
            self._clean(rid)
        self.request_run()
        return rec.get("name") or rid

    def _clean(self, rid: str) -> None:
        """Під'єднали заново чи прибрали: лік простоїв і зниклих починається спочатку."""
        self._snap.pop(rid, None)
        for d in (self._down, self._gone):
            for k in [k for k in d if k[0] == rid]:
                del d[k]

    # ---- знімок ----
    def _refresh(self, rec: dict, max_age: float) -> dict:
        with self._lock:
            one = self._busy.setdefault(rec["id"], threading.RLock())
        with one:
            return self._look(rec, max_age)

    def _look(self, rec: dict, max_age: float) -> dict:
        now, live = self._now(), None
        with self._lock:
            s = self._snap.get(rec["id"])
            if s and now - s["at"] < max_age and not s["error"]:
                return s
        prev = s or {"data": None, "fails": 0, "ok_at": None}
        try:
            live = self._router(rec)
            data = live.snapshot()
            seen = data.get("at") or now           # провайдер міг віддати запам'ятований знімок: той самий погляд двічі не рахуємо
            s = {"at": now, "ok_at": seen, "data": data, "error": "", "auth": False, "busy": False, "busy_at": None, "fails": 0}
            if self._live.get(rec["id"]) is live and (not data.get("at") or data["at"] != (prev["data"] or {}).get("at")):
                self._note(rec, prev["data"], data, seen)
        except RouterError as e:
            busy = isinstance(e, RouterBusy)       # на сторінці роутера людина: скільки б це не тривало, це не збій
            s = {**prev, "at": now, "error": str(e), "auth": isinstance(e, (RouterAuth, RouterCert)), "busy": busy, "fails": prev["fails"] + (not busy and not e.held),
                 "busy_at": (prev.get("busy_at") or now) if busy else None}
        except Exception as e:                    # noqa: BLE001 — чужий провайдер або нова версія прошивки
            self.log.warning("мережа: знімок «%s» не вдався: %r", rec["id"], e)
            s = {**prev, "at": now, "error": "Роутер відповів незрозуміло.", "auth": False, "busy": False, "busy_at": None, "fails": prev["fails"] + 1}
        with self._lock:
            if self._here(rec) and (live is None or self._live.get(rec["id"]) is live):      # поки читали, роутер могли прибрати чи під'єднати заново
                self._snap[rec["id"]] = s
        return s

    def _stale(self, rid: str) -> None:
        """Наступний погляд перечитає роутер. Знімка може вже й не бути: роутер від'єднали, поки він відповідав."""
        with self._lock:
            s = self._snap.get(rid)
            if s:
                s["at"] = 0.0

    def _note(self, rec: dict, old: dict | None, new: dict, now: float) -> None:
        """Запам'ятати зміни радіо (поріг, що діяв у момент обриву) і, якщо роутер журналу не має, — хто зник і повернувся."""
        dirty = False
        for d in new["devices"]:
            for r in d.get("radios") or []:
                row, log = [now, r.get("min_signal"), r.get("power_mode"), r.get("channel")], self._radio_log.setdefault(f"{d['id']}|{r['band']}", [])
                if not log or log[-1][1:] != row[1:]:
                    log.append(row)
                    del log[:-50]
                    dirty = True
        if "events" not in self._router(rec).caps and old:
            was, here, blind = {c["id"]: c for c in old["clients"]}, {c["id"]: c for c in new["clients"]}, set(new.get("blind") or [])
            names = {d["id"]: d["name"] for d in new["devices"]}

            def add(kind, c, at=now, **kw):
                self._own.append({"at": at, "router": rec["id"], "kind": kind, "client": c["id"], "name": c["name"], "device": c.get("device"),
                                  "device_name": names.get(c.get("device")), "to": None, "to_name": None, "signal": c.get("signal"),
                                  "band": c.get("band"), "lasted": c.get("uptime"), "text": "", **kw})
            for m, c in was.items():
                if m not in here and (rec["id"], m) not in self._gone and c.get("device") not in blind:
                    self._gone[rec["id"], m] = {"at": now, "c": c, "told": False}
            for (rid, m), g in list(self._gone.items()):
                if rid != rec["id"]:
                    continue
                if m in here:
                    if g["told"]:
                        add("connected", here[m])
                    del self._gone[rid, m]
                elif not g["told"] and now > g["at"] and g["c"].get("device") not in blind:      # немає у двох знімках поспіль
                    add("disconnected", g["c"], g["at"])
                    g["told"] = True
            for m, c in here.items():
                p = was.get(m)
                if p and p.get("device") and c.get("device") and p["device"] != c["device"]:
                    add("roamed", p, to=c["device"], to_name=names.get(c["device"]), signal=c.get("signal"))
            dirty = dirty or bool(self._own)
            del self._own[:-MAX_OWN]
        if dirty:
            try:
                self._file.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._file.with_suffix(".tmp")
                tmp.write_text(json.dumps({"radios": self._radio_log, "events": self._own}, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self._file)
            except OSError as e:
                self.log.warning("мережа: стан не записано: %r", e)

    def _all(self, max_age: float = 30) -> list[tuple[dict, dict]]:
        """[(запис роутера, знімок)] — лише ті, від яких є дані."""
        recs = self._records()
        if not recs:
            _no("Роутер не під'єднано. Це робить власник: «Налаштування» → «Мережа».")
        out = [(r, s) for r in recs if (s := self._refresh(r, max_age))["data"]]
        if not out:
            _no(self._snap[recs[0]["id"]]["error"] or "Роутер не відповідає.")
        return out

    def cached(self) -> list[tuple[dict, dict | None]]:
        """[(запис роутера, останній знімок або None)] — лише з пам'яті, без запиту до роутера: вартовий безпеки (AH-204)
        не має ні додавати роутерові роботи, ні впливати на лік невдалих спроб."""
        with self._lock:
            pairs = [(r, self._snap.get(r["id"])) for r in self._records()]
        # Частину точок не видно — перелік клієнтів неповний (whole: невідомо лише, хто на якій точці, а перелік цілий).
        part = lambda s: s and not s["error"] and (s["data"] or {}).get("blind") and not s["data"].get("whole")
        return [(r, {**s, "error": "partial"} if part(s) else s) for r, s in pairs]

    def _events(self, rec: dict, hours: float, client: str | None = None, kinds: tuple | None = None) -> list[dict]:
        r = self._router(rec)
        if "events" in r.caps:
            return r.events(hours, client, kinds)
        since = self._now() - hours * 3600
        return [e for e in reversed(self._own) if e["at"] >= since and e["router"] == rec["id"] and (not client or e["client"] == client)
                and (not kinds or e["kind"] in kinds)]

    def _limit_at(self, device: str | None, band: str | None, at: float) -> int | None:
        """Поріг відсікання, що діяв тоді. До першого запису — найдавніший відомий."""
        log = self._radio_log.get(f"{device}|{band}") or []
        return log[max(0, bisect.bisect_right([x[0] for x in log], at) - 1)][1] if log else None

    # ---- хто відпадає ----
    def _find_trouble(self, rec: dict, data: dict) -> list[dict]:
        drops: dict[str, list] = {}
        for e in self._events(rec, 24, None, ("disconnected",)):
            if e["client"]:
                drops.setdefault(e["client"], []).append(e)
        here = {c["id"]: c for c in data["clients"]}
        names = {**{c["id"]: c["name"] for c in data.get("known") or []}, **{m: c["name"] for m, c in here.items()}}
        limits = {(d["id"], r["band"]): r.get("min_signal") for d in data["devices"] for r in d.get("radios") or []}
        out = []
        for m in set(drops) | set(here):
            ev, c = drops.get(m, []), here.get(m)
            if (_random_mac(m) and not (c or {}).get("wired")) or len({e["device"] for e in ev}) > 2:
                continue                                           # телефон чи ноутбук: відходить разом із людиною
            weak = sum(1 for e in ev if _cut(e, self._limit_at(e["device"], e["band"], e["at"])))
            limit = limits.get((c.get("device"), c.get("band"))) if c else None
            edge = bool(c and not c["wired"] and limit is not None and c.get("signal") is not None and c["signal"] - limit <= 2)
            if len(ev) < 3 and weak < 2 and not edge:
                continue
            why = ("точка відключає його за слабкий сигнал" if weak and weak * 2 >= len(ev) else
                   f"сигнал {c['signal']} dBm, поріг відсікання {limit}" if edge else "")
            out.append({"id": m, "router": rec["id"], "name": names.get(m) or ev[0]["name"] or m, "drops": len(ev), "weak": weak, "online": c is not None,
                        "signal": (c or {}).get("signal"), "reason": why})
        return sorted(out, key=lambda x: (not x["reason"], -x["drops"], x["name"]))

    # ---- «це не проблема» (AH-245) ----
    def _ignored(self) -> dict[str, dict]:
        """Пристрої, чиї обриви власник назвав звичайними: id клієнта → {id, name, comment, at, by}."""
        out: dict[str, dict] = {}
        for r in self.facade.config.get("network.ignored", []) or []:
            if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].strip():
                cid = r["id"].strip().lower()
                out[cid] = {"id": cid, "name": _line(r.get("name"), 80) or cid, "comment": _line(r.get("comment"), MAX_COMMENT),
                            "at": r["at"] if isinstance(r.get("at"), (int, float)) and not isinstance(r["at"], bool) else None, "by": _line(r.get("by"), 60)}
        return out

    def _split(self) -> tuple[list[dict], list[dict]]:
        """Перелік тих, що відпадають, без ігнорованих — і самі ігноровані з тим, що з ними зараз."""
        ign = self._ignored()
        now = {t["id"].lower(): t for t in self._trouble}
        rest = [t for t in self._trouble if t["id"].lower() not in ign]
        rows = [{**r, "drops": (now.get(i) or {}).get("drops", 0), "dropping": i in now, "online": (now.get(i) or {}).get("online")} for i, r in ign.items()]
        return rest, sorted(rows, key=lambda x: x["name"].lower())

    def ignore(self, client: str, on: bool, comment: str, actor: str) -> dict:
        """Позначити «обриви цього пристрою — не проблема» з поясненням або зняти позначку. Журнал подій і розбір лишаються."""
        cid = str(client or "").strip().lower()
        with self._lock:                   # читання, зміна й запис — разом: дві позначки водночас не мають загубити одна одну
            row = self._mark(cid, on, comment, actor)
        self.request_run()
        return row

    def _mark(self, cid: str, on: bool, comment: str, actor: str) -> dict:
        rows = self._ignored()
        if not on:
            row = rows.pop(cid, None)
            if row is None:
                _no("Цей пристрій і так не ігнорується.")
        else:
            known = {t["id"].lower(): t["name"] for t in self._trouble}
            with self._lock:
                for s in self._snap.values():
                    for c in ((s.get("data") or {}).get("known") or []) + ((s.get("data") or {}).get("clients") or []):
                        known.setdefault(str(c["id"]).lower(), c["name"])
            if cid not in rows and cid not in known:
                _no("Такого пристрою в мережі не знайдено.")
            if cid not in rows and len(rows) >= MAX_IGNORED:
                _no(f"Ігнорованих пристроїв уже {MAX_IGNORED}: спершу поверніть котрийсь.")
            row = rows[cid] = {"id": cid, "name": _line(known.get(cid), 80) or rows.get(cid, {}).get("name") or cid, "comment": _line(comment, MAX_COMMENT),
                               "at": round(self._now()), "by": _line(actor, 60)}
        self.facade.config.set("network.ignored", list(rows.values()))
        return row

    # ---- нагляд ----
    def tick(self) -> dict:
        now, links, problems = self._now(), [], {}
        recs = self._records()

        def add(id, state, title, detail=""):
            links.append({"id": id, "state": state, "title": title, "detail": detail})
            if state == "warn":
                problems[id] = title
        look = now - self._trouble_at >= EVENTS_EVERY
        found: list[dict] = []
        for rec in recs:
            s = self._refresh(rec, 0)
            if not self._here(rec):                # прибрали посеред такту
                continue
            rid, name = "lan:router:" + rec["id"], rec.get("name") or rec["id"]
            if s["error"]:
                blind = s["busy"] and now - s["busy_at"] >= BUSY_LONG       # забута вкладка: пів дня без нагляду — уже новина
                if blind:
                    add(rid, "warn", f"Роутер «{name}»: у ньому пів дня хтось не виходить, тому Mozok не бачить мережі")
                    found += [t for t in self._trouble if t["router"] == rec["id"]]
                    continue
                loud = s["auth"] or s["fails"] >= 3 and not s["busy"]
                add(rid, "warn" if loud else "unknown", f"Роутер «{name}»: {s['error']}" if s["auth"] or s["busy"] else f"Роутер «{name}» не відповідає",
                    "" if s["auth"] else "стан мережі зараз невідомий")
                found += [t for t in self._trouble if t["router"] == rec["id"]]
                continue
            data = s["data"]
            self._watch(add, data, s["ok_at"], rec["id"], name)
            if look:
                try:
                    found += self._find_trouble(rec, data)
                except RouterError as e:
                    self.log.info("мережа: журнал «%s» не прочитано: %s", rec["id"], e)
                    found += [t for t in self._trouble if t["router"] == rec["id"]]
        if look and recs:
            self._trouble, self._trouble_at = found, now
        elif not recs:
            self._trouble = []
        t = self._split()[0]
        if t:
            add("lan:clients", "ok", f"Пристрої, що відпадають від мережі: {len(t)}", ", ".join(x["name"] for x in t[:3]) + (f" та ще {len(t) - 3}" if len(t) > 3 else ""))
        changed = set(problems) != set(self.confirmed)
        self.confirmed, self.links = problems, links
        if changed:
            self.log.info("мережа: %s", "; ".join(problems.values()) or "усе гаразд")
            self.facade.run_engine_now("watchdog")
        return {"links": links, "routers": len(recs), "trouble": len(t)}

    def _watch(self, add, data: dict, now: float, rid: str, name: str) -> None:
        own, rid = rid, "lan:router:" + rid
        wan = data.get("wan") or []
        up = [w for w in wan if w["up"]]
        for w in wan:
            if w["up"]:
                self._down.pop((own, "wan:" + w["id"]), None)
            elif now - self._down.setdefault((own, "wan:" + w["id"]), now) >= TICK - 15:      # два погляди; такт може прийти трохи раніше
                add(f"{rid}:wan:{w['id']}", "warn", f"Канал інтернету «{w['name']}» не працює",
                    f"дім на каналі «{up[0]['name']}»" if up else "інших каналів немає")
        if up:
            add(f"{rid}:wan", "ok", "Інтернет: " + ", ".join(w["name"] for w in up), ", ".join(f"{w['latency']} мс" for w in up if w.get("latency") is not None))
        lost = 0
        for d in data["devices"]:
            key = "dev:" + d["id"]
            if d["state"] == "online":
                self._down.pop((own, key), None)
                continue
            lost += 1
            since = self._down.setdefault((own, key), now)
            if now - since >= DOWN_SEC:
                word = {"ap": "Точка доступу", "switch": "Комутатор", "gateway": "Шлюз"}.get(d["kind"], "Мережевий пристрій")
                add("lan:" + key, "warn", f"{word} «{d['name']}» не на зв'язку", f"уже {_span(now - since)}" if d["state"] == "offline" else "довго переналаштовується або оновлюється")
        total = len(data["devices"])
        add(rid, "ok", f"Мережа «{name}» працює", f"пристроїв на зв'язку: {total - lost} з {total}, клієнтів: {len(data['clients'])}")

    # ---- для інтерфейсу ----
    def describe(self) -> dict:
        rows = []
        for rec in self._records():
            s = self._refresh(rec, 60)
            cls = self._types.get(rec.get("type"))
            rows.append({"id": rec["id"], "type": rec.get("type"), "type_title": cls.title if cls else rec.get("type"), "url": rec["url"], "user": rec.get("user") or "",
                         "name": rec.get("name") or rec["id"], "model": rec.get("model") or "", "version": rec.get("version") or "",
                         "caps": sorted(cls.caps) if cls else [], "error": s["error"], "at": s.get("ok_at"), "plain": rec["url"].startswith("http://"),
                         "devices": (s["data"] or {}).get("devices") or [], "clients": (s["data"] or {}).get("clients") or [], "wan": (s["data"] or {}).get("wan") or []})
        trouble, ignored = self._split()
        return {"routers": rows, "types": self.types(), "trouble": trouble, "ignored": ignored, "trouble_at": self._trouble_at or None}


def _line(v, limit: int) -> str:
    """Рядок від людини чи з файла: без переносів і керівних знаків, обмеженої довжини."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(v or "")).split())[:limit]


def _quiet(fn, *a):
    try:
        return fn(*a)
    except Exception:                             # noqa: BLE001
        return None


def register(reg, net: Network) -> None:
    from .checks import Check

    def run(_wd, _mem, _auth):
        return list(net.confirmed.items())
    reg.register(Check("lan", "Роутер і точки доступу", GROUP, ("lan:",), "Мережа працює", run,
                       "Роутер, канали інтернету, точки доступу й комутатори. Пристрої, що часто відпадають, показує без сповіщення.", lambda: net.links))
