"""Інциденти (AH-202): пов'язані збої — одна подія з хронологією, а не серія сповіщень.

Блекаут чи збій мережі дає десяток проблем одразу (Zigbee, камери, інтеграції), а потім стільки ж «відновлено».
Цей модуль стоїть між шиною алертів і нотифікатором:

  • кілька НОВИХ проблем, що прийшли разом (BURST за HOLD секунд), відкривають інцидент — іде ОДНЕ сповіщення;
  • «Home Assistant не відповідає» відкриває інцидент сам. Саме це сповіщення йде, як і раніше, одразу й напряму —
    інцидент його не затримує. Доки HA лежить, вартовий інших перевірок не робить, тож решта збоїв приходить, коли
    HA повернувся: інцидент чекає на них ще ROOT_GRACE і лише тоді закривається;
  • доки інцидент відкритий, «відновлено» його проблем лягають у хронологію без окремих сповіщень, а нові проблеми
    (протягом JOIN від останньої події) — ОДНИМ сповіщенням «інцидент росте» на кожну пачку (хід вартового):
    жодна нова проблема не лишається без сповіщення, критична — критичним;
  • проблем не лишилось — одне підсумкове сповіщення; не відновилось за REMIND — одне «що лишилось»; через MAX_AGE
    інцидент закривається з переліком того, що лишилось (далі ці проблеми живуть як звичайні).

Запобіжники: збій у самому обліку не губить алертів — пачка йде в нотифікатор, як без цього модуля; хронологія
повна (MAX_EVENTS) — нові проблеми йдуть звичайними сповіщеннями; сповіщення шлються вже без замка модуля.

Одинока проблема інцидентом не стає й іде в нотифікатор, як ішла. Імовірна причина — висновок із того, які розділи
впали першими; це підказка, а не діагноз, і так вона й підписана. Тексти проблем приходять із перевірок (у них
бувають назви пристроїв): модуль їх лише переказує, нічого з них не виконує.
"""
from __future__ import annotations
import json
import pathlib
import threading
import time

from . import paths
from .events import Alert, NEW, RESOLVED

STATE = paths.STATE / "incidents.json"
HOLD = 3.0            # скільки чекаємо решту сплеску, перш ніж вирішити, інцидент це чи окремі проблеми, с
BURST = 3             # стільки різних нових проблем разом — уже інцидент
JOIN = 45 * 60        # нова проблема приєднується до відкритого інциденту, якщо від його останньої події минуло не більше, с
REMIND = 60 * 60      # коли сказати, що частина не відновилась, с
MAX_AGE = 24 * 3600   # найдовший інцидент, с
KEEP = 30             # скільки інцидентів пам'ятаємо
MAX_EVENTS = 200      # найбільше подій у хронології одного інциденту
MAX_TEXT = 500        # найдовший текст проблеми в хронології
SHOWN = 6             # скільки проблем називаємо в сповіщенні
ROOT_KEYS = ("ha:down",)
ROOT_GRACE = 20 * 60  # скільки інцидент «HA не відповідав» чекає на наслідки після повернення HA, с
WITHDRAWN = "Перевірку призупинено: Mozok за цим більше не стежить"

CAUSES = {
    "ha_alone": "Home Assistant або комп'ютер, на якому він працює, не відповідав",
    "ha": "Home Assistant або комп'ютер, на якому він працює, не відповідав; решта збоїв, імовірно, наслідок",
    "power": "Збої почались із живлення: імовірно, зникла напруга",
    "network": "Збої почались із мережі: імовірно, роутер чи точка доступу",
    "one": "Усі збої в одному розділі: «{group}»",
    "many": "Збої одразу в кількох розділах ({groups}): схоже на спільну причину — живлення або мережу",
    "none": "Спільну причину Mozok не визначив",
}


def _clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _minutes(sec: float) -> str:
    m = max(1, round(sec / 60))
    return f"{m} хв" if m < 120 else f"{round(m / 60)} год"


class Incidents:
    def __init__(self, log, forward, announce, group_of=None, journal=None, path: pathlib.Path = STATE, now=time.time, timer=threading.Timer):
        """forward(alert) — звичайна проблема йде в нотифікатор; announce(text, critical) — сповіщення про інцидент;
        group_of(key) -> (id, назва) | None — до якого розділу огляду належить проблема."""
        self.log, self._forward, self._announce = log, forward, announce
        self._group_of, self._journal, self._path, self._now, self._timer_cls = group_of or (lambda k: None), journal, path, now, timer
        self._lock = threading.RLock()
        self._buf: list[Alert] = []
        self._timer = None
        self._gen = 0                         # номер таймера: спізнілий таймер попередньої пачки нічого не зливає
        self._out: list[tuple[str, bool]] = []   # сповіщення, складені під замком; шлемо вже без нього
        self._items: list[dict] = []          # найновіший перший; відкритий — щонайбільше один
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._items = [i for i in raw.get("items", []) if self._valid(i)][:KEEP]
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        for i in [i for i in self._items if not i.get("ended")][1:]:      # відкритий — один; зайві з ушкодженого файла закриваємо
            i["ended"], i["left"] = i.get("last") or i["started"], sorted(self._active(i))

    @staticmethod
    def _valid(i) -> bool:
        """Запис із файла має рівно ту форму, на яку розраховує решта коду: чужий чи ушкоджений — геть."""
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
        if not (isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"] and num(i.get("started")) and isinstance(i.get("events"), list)):
            return False
        if not (i.get("ended") is None or num(i["ended"])) or not num(i.get("last", 0)) or not num(i.get("grace", 0)):
            return False
        if not num(i.get("dropped", 0)) or not isinstance(i.get("cause", ""), str):
            return False
        return all(isinstance(e, dict) and e.get("kind") in (NEW, RESOLVED) and isinstance(e.get("key"), str) and isinstance(e.get("message"), str)
                   and num(e.get("ts")) for e in i["events"])

    # ---- зберігання ----
    def _save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            tmp.write_text(json.dumps({"items": self._items[:KEEP]}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._path)
        except Exception as e:                    # noqa: BLE001 — незбережений облік не має зірвати сповіщення
            self.log.warning("інциденти: не вдалося зберегти: %r", e)

    def _open(self) -> dict | None:
        return next((i for i in self._items if not i.get("ended")), None)

    @staticmethod
    def _active(inc: dict) -> dict[str, str]:
        """Проблеми інциденту, що ще не минули: ключ → текст."""
        live: dict[str, str] = {}
        for e in inc["events"]:
            if e["kind"] == NEW:
                live[e["key"]] = e["message"]
            else:
                live.pop(e["key"], None)
        return live

    @staticmethod
    def _keys(inc: dict) -> list[str]:
        return list(dict.fromkeys(e["key"] for e in inc["events"] if e["kind"] == NEW))

    def _group(self, key: str):
        try:
            g = self._group_of(key)
            return (str(g[0]), str(g[1])) if g else None
        except Exception as e:                    # noqa: BLE001 — розділ лише прикраса хронології
            self.log.warning("інциденти: розділ для %s не визначено: %r", key, e)
            return None

    def _event(self, inc: dict, a: Alert, message: str | None = None):
        """Подія в хронологію. Нова проблема сюди потрапляє, лише доки є місце (див. _take); «минуло» — завжди:
        інакше інцидент не закрився б."""
        g = self._group(a.key)
        inc["events"].append({"ts": a.ts, "kind": RESOLVED if a.kind == RESOLVED else NEW, "key": a.key[:200],
                              "message": str(a.message if message is None else message)[:MAX_TEXT], "severity": a.severity, "group": g[1] if g else ""})
        inc["last"] = a.ts

    # ---- причина ----
    def _cause(self, inc: dict) -> str:
        first = [e for e in inc["events"] if e["kind"] == NEW]
        if not first:
            return CAUSES["none"]
        t0 = first[0]["ts"]
        early = [e for e in first if e["ts"] - t0 <= HOLD + 60] or first     # перший сплеск: він і показує, з чого почалось
        if any(e["key"] in ROOT_KEYS for e in early):                        # HA впав ПЕРШИМ; пізніше падіння причини не міняє
            return CAUSES["ha"] if any(e["key"] not in ROOT_KEYS for e in first) else CAUSES["ha_alone"]
        ids = [(self._group(e["key"]) or ("", e.get("group") or ""))[0] for e in early]
        names = list(dict.fromkeys(e["group"] for e in early if e.get("group")))
        if "power" in ids:
            return CAUSES["power"]
        if "network" in ids and len(set(ids)) > 1:
            return CAUSES["network"]
        if len(names) == 1 and all(e.get("group") for e in early):
            return CAUSES["one"].format(group=names[0])
        if len(names) > 1:
            return CAUSES["many"].format(groups=", ".join(f"«{n}»" for n in names[:4]))
        return CAUSES["none"]

    # ---- вхід із шини ----
    def on_alert(self, alert: Alert):
        if alert.source == "ha":                  # HA лежить: сповіщення йде одразу й напряму, як завжди
            self._forward(alert)
            with self._lock:
                try:
                    self._take([alert], direct=True)
                except Exception as e:            # noqa: BLE001 — саме сповіщення вже пішло
                    self.log.warning("інциденти: облік зірвався: %r", e)
                out, self._out = self._out, []
            self._deliver(out, [])
            return
        with self._lock:
            self._buf.append(alert)
            if self._timer:
                self._timer.cancel()
            self._gen += 1
            gen = self._gen
            self._timer = self._timer_cls(HOLD, lambda: self.flush(gen))
            self._timer.daemon = True
            self._timer.start()

    def flush(self, gen: int | None = None):
        """Розібрати зібрану пачку. gen — номер таймера: спізнілий таймер старої пачки нової не чіпає."""
        with self._lock:
            if gen is not None and gen != self._gen:
                return
            batch, self._buf, self._timer = self._buf, [], None
            try:
                passed = self._take(batch)
            except Exception as e:                # noqa: BLE001 — облік зламався: алерти йдуть, як без цього модуля
                self.log.warning("інциденти: облік зірвався, пачка йде звичайними сповіщеннями: %r", e)
                passed = list(batch)
            out, self._out = self._out, []
        self._deliver(out, passed)

    def _deliver(self, out: list, passed: list):
        """Надсилання — без замка: повільний канал не має тримати огляд і наступні алерти."""
        for text, critical in out:
            try:
                self._announce(text, critical)
            except Exception as e:                # noqa: BLE001 — сповіщення не має зірвати решту
                self.log.warning("інциденти: сповіщення не пішло: %r", e)
        for a in passed:
            try:
                self._forward(a)
            except Exception as e:                # noqa: BLE001
                self.log.warning("інциденти: алерт %s не передано: %r", a.key, e)

    def _take(self, batch: list[Alert], direct: bool = False) -> list[Alert]:
        """Розкласти алерти: в інцидент чи далі в нотифікатор (їх повертає). direct — сповіщення вже пішло напряму."""
        now, inc, passed = self._now(), self._open(), []
        live = set(self._active(inc)) if inc is not None else set()
        last = {a.key: a.kind for a in batch}
        # Проблема, що з'явилась і минула в межах однієї пачки, інцидентові не належить: обидва алерти йдуть далі.
        blip = {a.key for a in batch if a.kind != RESOLVED and last[a.key] == RESOLVED and a.key not in live}
        fresh: list[Alert] = []
        joined: list[Alert] = []
        for a in batch:
            if a.key in blip:
                if not direct:
                    passed.append(a)
            elif a.kind == RESOLVED:
                if inc is not None and a.key in self._active(inc):
                    self._event(inc, a)
                    if a.key in ROOT_KEYS:        # HA повернувся: наслідки вартовий побачить лише тепер
                        inc["grace"] = now + ROOT_GRACE
                elif not direct:
                    passed.append(a)
            elif inc is not None and now - inc.get("last", inc["started"]) <= JOIN:
                if a.key in self._active(inc):    # уже в інциденті: друге «нова» нічого не додає
                    continue
                if len(inc["events"]) >= MAX_EVENTS:      # хронологія повна: проблема йде звичайним сповіщенням
                    inc["dropped"] = inc.get("dropped", 0) + 1
                    if not direct:
                        passed.append(a)
                    continue
                self._event(inc, a)
                if not direct:
                    joined.append(a)
            else:
                fresh.append(a)
        if joined:                                # жодна нова проблема не лишається без сповіщення
            total = len(self._keys(inc))
            self._say(f"⚠️ Інцидент росте: нових збоїв — {len(joined)}, разом {total}, відновилось {total - len(self._active(inc))}.\n"
                      + self._list(a.message for a in joined), any(a.severity == "critical" for a in joined))
            inc["announced"] = True
        if fresh:
            keys = list(dict.fromkeys(a.key for a in fresh))
            if direct or len(keys) >= BURST:
                if inc is not None:               # попередній давно мовчить: закриваємо з тим, що лишилось, і кажемо про це
                    self._close(inc, now)
                inc = {"id": self._new_id(fresh[0].ts), "started": fresh[0].ts, "last": fresh[0].ts, "events": [], "reminded": False, "ended": None,
                       "announced": not direct}
                self._items.insert(0, inc)
                for a in fresh:
                    self._event(inc, a)
                inc["cause"] = self._cause(inc)
                if not direct:
                    self._say(self._opened_text(inc), any(a.severity == "critical" for a in fresh))
                self._note("incident.open", None, f"Інцидент: збоїв одразу — {len(keys)}. {inc['cause']}")
            elif not direct:
                passed += fresh
        if inc is not None and not inc.get("ended"):
            inc["cause"] = self._cause(inc)
            if not self._active(inc) and now >= inc.get("grace", 0):
                self._close(inc, now)
        self._items = self._items[:KEEP]
        self._save()
        return passed

    def _new_id(self, ts: float) -> str:
        """Номер із часу початку: не повторюється після втрати файла, тож стара розмова «Розбір агента» не пристане до нового інциденту."""
        base, n = f"i{int(ts)}", 1
        iid = base
        while any(i["id"] == iid for i in self._items):
            n += 1
            iid = f"{base}-{n}"
        return iid

    def withdraw(self, keys, why: str = WITHDRAWN):
        """За цими проблемами більше не стежать (перевірку призупинено): в інциденті вони не «лишились»."""
        with self._lock:
            inc = self._open()
            if inc is None:
                return
            now, hit = self._now(), [k for k in keys if k in self._active(inc)]
            if not hit:
                return
            for k in hit:
                self._event(inc, Alert(key=k, message=why, severity="info", kind=RESOLVED, ts=now), why)
            if not self._active(inc) and now >= inc.get("grace", 0):
                self._close(inc, now)
            self._save()
            out, self._out = self._out, []
        self._deliver(out, [])

    # ---- час ----
    def tick(self):
        """Раз на хвилину: нагадати про те, що не відновилось, і закрити завершений чи застарілий інцидент."""
        with self._lock:
            inc, now = self._open(), self._now()
            if inc is None:
                return
            age = now - inc["started"]
            left = self._active(inc)
            if age >= MAX_AGE or (not left and now >= inc.get("grace", 0)):
                self._close(inc, now)
            elif age >= REMIND and not inc.get("reminded") and left:
                inc["reminded"] = True
                total = len(self._keys(inc))
                if inc.get("announced"):          # інцидент з одного «HA не відповідає» має свої прямі сповіщення
                    self._say(f"⚠️ Інцидент триває {_minutes(age)}: відновилось {total - len(left)} з {total}. Лишилось:\n" + self._list(left.values()), False)
            else:
                return
            self._save()
            out, self._out = self._out, []
        self._deliver(out, [])

    def _close(self, inc: dict, now: float):
        left, total = self._active(inc), len(self._keys(inc))
        inc["ended"], inc["left"] = now, sorted(left)
        inc["cause"] = self._cause(inc)
        span = _minutes(now - inc["started"])
        if left:
            text = f"Інцидент закрито через {span}: відновилось {total - len(left)} з {total}. Лишилось:\n" + self._list(left.values())
        else:
            text = f"✅ Інцидент завершено за {span}: проблем не лишилось, збоїв було {total}. {inc['cause']}."
        # Інцидент з одного «HA не відповідає» вже мав свої прямі сповіщення: підсумок був би повтором.
        if inc.get("announced"):
            self._say(text, False)
        self._note("incident.close", not left, text.replace("✅ ", "").replace("\n", " "))

    # ---- тексти ----
    @staticmethod
    def _list(messages) -> str:
        rows = [str(m) for m in messages]
        return "\n".join("• " + m for m in rows[:SHOWN]) + (f"\n… і ще {len(rows) - SHOWN}" if len(rows) > SHOWN else "")

    def _opened_text(self, inc: dict) -> str:
        live = self._active(inc)
        return (f"⚠️ Інцидент: збоїв одразу — {len(live)}. {inc['cause']}.\n" + self._list(live.values())
                + "\nMozok збирає їх в одну подію й повідомить, коли все відновиться.")

    def _say(self, text: str, critical: bool):
        self._out.append((text, critical))        # піде з _deliver, коли замок відпущено

    def _note(self, action: str, ok, text: str):
        if self._journal is None:
            return
        try:
            self._journal.add("ядро", action, ok, text[:SHOWN * (MAX_TEXT + 10) + 200])      # перелік цілком: обрізаний посеред слова не перекласти
        except Exception as e:                    # noqa: BLE001
            self.log.warning("інциденти: запис у журнал не вдався: %r", e)

    # ---- для вікна й агентів ----
    def public(self, inc: dict) -> dict:
        left, keys = self._active(inc), self._keys(inc)
        healed = [k for k in keys if k not in left]
        return {"id": inc["id"], "started": inc["started"], "ended": inc.get("ended"), "open": not inc.get("ended"),
                "cause": inc.get("cause") or CAUSES["none"], "total": len(keys), "healed": len(healed),
                "left": [{"key": k, "message": m} for k, m in left.items()],
                "events": [{"ts": e["ts"], "kind": e["kind"], "key": e["key"], "message": e["message"], "group": e.get("group") or "",
                            "severity": e.get("severity") or "warning"} for e in inc["events"]],
                **({"dropped": inc["dropped"]} if inc.get("dropped") else {})}

    def list(self, limit: int = KEEP) -> list[dict]:
        with self._lock:
            return [self.public(i) for i in self._items[:max(1, min(int(limit), KEEP))]]

    def current(self) -> dict | None:
        """Відкритий інцидент коротко — для огляду."""
        with self._lock:
            inc = self._open()
            if inc is None:
                return None
            p = self.public(inc)
            return {k: p[k] for k in ("id", "started", "cause", "total", "healed")}

    def get(self, iid: str) -> dict | None:
        with self._lock:
            inc = next((i for i in self._items if i["id"] == iid), None)
            return self.public(inc) if inc else None

    def start(self):
        """Фоновий хід раз на хвилину (у тестах tick викликають самі)."""
        def loop():
            while True:
                time.sleep(60)
                try:
                    self.tick()
                except Exception as e:            # noqa: BLE001
                    self.log.warning("інциденти: %r", e)
        threading.Thread(target=loop, daemon=True, name="incidents").start()
