"""Журнал змін автоматизацій, скриптів і сцен Home Assistant (AH-205): що змінилось, хто змінив, повернути як було.

Раз на TICK секунд Mozok читає чинні тексти (одне коротке з'єднання WebSocket, файлів Home Assistant не чіпає) і порівнює
з тими, що пам'ятає. Різниця — рядок журналу з текстом «до» і «після». Зміну, яку зробив сам Mozok, підписано тим, хто
її зробив; для решти автор невідомий: Home Assistant не каже, яка людина чи програма переписала текст.

Повернення — дія власника: чинний текст звіряється з тим, який він бачив, новий перевіряє сам Home Assistant, стара
версія лягає в `ha_backups`, а якщо текст не завантажився — усе повертається назад (ha_tools.put). Описане в YAML-пакетах
тут видно, але повернути звідси не можна: Home Assistant не дає такого писати.

Чого тут немає: знімка всіх файлів configuration.yaml — їх Home Assistant своїм API не віддає.
"""
from __future__ import annotations
import difflib
import hashlib
import json
import pathlib
import threading
import time
import uuid

from . import ha_tools as ht, paths
from .engines.base import Engine

_CURRENT = paths.STATE / "ha_changes.json"
_LOG = paths.STATE / "ha_changes.jsonl"
TICK = 600
VERSION = 1
MAX_ROWS = 3000              # стільки змін зберігаємо; старіші зникають, коли назбирається вдвічі більше байтів чи рядків
MAX_BYTES = 20 * 2 ** 20
MAX_SCENES = 40              # сцени читаються по одній: більше за раз не питаємо
SHOW = 60
MAX_DIFF = 300
WAIT = 12


class ChangesError(Exception):
    """Текст для людини."""


def _clean(cfg: dict) -> dict:
    return {k: v for k, v in cfg.items() if k != "id"}


def diff(before: dict | None, after: dict | None) -> list[str]:
    """Рядки «−/+» без службових заголовків; позначка @@ відділяє шматки."""
    a, b = (ht._dump(x).splitlines() if x else [] for x in (before, after))
    out = ["@@" if x.startswith("@@") else x for x in list(difflib.unified_diff(a, b, lineterm="", n=2))[2:]]
    return out[1:] if out[:1] == ["@@"] else out


class HaChanges(Engine):
    name = "ha_changes"

    def __init__(self, facade, log, current: pathlib.Path = _CURRENT, journal: pathlib.Path = _LOG, now=time.time):
        super().__init__(facade, log, TICK)
        self._file, self._log, self._now = current, journal, now
        self._lock = threading.RLock()            # дані
        self._busy = threading.RLock()            # звірка й запис самим Mozok: одне за одним, інакше чергова звірка запише його зміну без підпису
        self._owed: dict[str, tuple[str, float]] = {}      # хто видалив те, що Home Assistant ще показує
        self._gone: dict[str, int] = {}           # зниклі: видаленою вважаємо, коли не видно двічі поспіль
        self.error = ""
        self.at: float | None = None
        try:
            raw = json.loads(current.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("v") != VERSION or not isinstance(raw.get("items"), dict):
                raise ValueError
        except (OSError, ValueError):
            raw = {}
        self._items: dict[str, dict] | None = raw.get("items")      # None — ще не бачили: перше читання — відлік, не зміни
        self.since: float | None = raw.get("since")
        self._home = raw.get("home")              # відбиток адреси: інший Home Assistant — новий відлік, а не сотня «видалено»

    # ---- читання з Home Assistant ----
    def _read(self) -> dict[str, dict] | None:
        """{ключ: {kind, id, entity, name, config}}; None — зараз порівнювати не можна (HA стартує чи в аварійному режимі)."""
        conf = ht._api("GET", "/api/config")
        if not isinstance(conf, dict) or conf.get("state") != "RUNNING" or conf.get("recovery_mode") or conf.get("safe_mode"):
            return None
        reg = ht._registry()
        rows = [s for s in ht._states() if s["entity_id"].split(".")[0] in ht.KINDS]
        asked = [s for s in rows if not s["entity_id"].startswith("scene.")]
        got = ht._ws(*[{"type": s["entity_id"].split(".")[0] + "/config", "entity_id": s["entity_id"]} for s in asked]) if asked else []
        out, scenes = {}, 0
        for s, r in list(zip(asked, got)) + [(s, None) for s in rows if s["entity_id"].startswith("scene.")]:
            eid, a = s["entity_id"], s.get("attributes") or {}
            kind = eid.split(".")[0]
            uid = str((a.get("id") if kind != "script" else None) or (reg.get(eid) or {}).get("unique_id") or (eid.split(".", 1)[1] if kind == "script" else ""))
            if kind == "scene":
                if not uid or scenes >= MAX_SCENES:           # сцени з інших інтеграцій свого тексту не мають
                    continue
                scenes += 1
                cfg = ht._config(kind, uid) if ht.re.fullmatch(r"[A-Za-z0-9_\-]{1,120}", uid) else None
            else:
                cfg = r.get("config") if isinstance(r, dict) else None
            key = f"{kind}:{uid or eid}"
            if not isinstance(cfg, dict):                     # є, але тексту не віддали: не видалено й не змінено
                out[key] = {}
                continue
            out[key] = {"kind": kind, "id": uid, "entity": eid, "name": ht._title(cfg), "config": _clean(cfg)}
        return out

    # ---- порівняння ----
    def capture(self, actor: str = "", only: str = "") -> int:
        """Звірити з Home Assistant і записати зміни. `only` — ключ, який щойно змінив сам Mozok від імені `actor`:
        його зміна підписується, а видалення не чекає другого підтвердження."""
        with self._busy:
            fresh = self._read()                 # мережа — не під замком даних: вікно не має чекати на Home Assistant
            if fresh is None:
                return 0
            with self._lock:
                return self._compare(fresh, actor, only)

    def _compare(self, fresh: dict, actor: str, only: str) -> int:
        t = round(self._now(), 1)
        home = hashlib.sha256(str(getattr(ht.link, "url", str)()).encode()).hexdigest()[:12]
        if self._items is None or self._home not in (None, home):
            self._gone, self._owed, self._home = {}, {}, home
            self._items, self.since, self.at = {k: v for k, v in fresh.items() if v}, t, t
            self._save()
            return 0
        rows, moved = [], False
        for key, new in fresh.items():
            self._gone.pop(key, None)
            old = self._items.get(key)
            if not new or (old and ht._hash(old["config"]) == ht._hash(new["config"])):
                if new and old and (old["entity"], old["name"]) != (new["entity"], new["name"]):
                    self._items[key], moved = new, True      # перейменували сутність: текст той самий
                continue
            rows.append(self._row(new, "changed" if old else "created", old and old["config"], new["config"], actor if key == only else "", t))
            self._items[key] = new
        self._owed = {k: v for k, v in self._owed.items() if t - v[1] < 2 * TICK}
        for key in [k for k in self._items if k not in fresh]:
            self._gone[key] = self._gone.get(key, 0) + 1
            who = self._owed.pop(key, ("",))[0]              # видалив Mozok, а Home Assistant прибрав її зі станів не одразу
            if self._gone[key] < 2 and key != only and not who:
                continue
            old = self._items.pop(key)
            self._gone.pop(key, None)
            rows.append(self._row(old, "deleted", old["config"], None, actor if key == only else who, t))
        before, self.at = self.at, t
        for r in rows:
            r["after_ts"] = before                           # коли востаннє бачили попередній текст: зміна сталась між цими миттями
        if rows:
            self._append(rows)
        if rows or moved:
            self._save()
        return len(rows)

    @staticmethod
    def _row(it: dict, what: str, before, after, who: str, t: float) -> dict:
        return {"id": uuid.uuid4().hex[:12], "ts": t, "what": what, "who": who, "kind": it["kind"], "cid": it["id"], "entity": it["entity"], "name": it["name"],
                "before": before, "after": after}

    def _save(self) -> None:
        tmp = self._file.with_suffix(".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"v": VERSION, "since": self.since, "home": self._home, "items": self._items}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
        except OSError as e:
            self.log.warning("зміни HA: стан не записався: %r", e)

    def _append(self, rows: list[dict]) -> None:
        try:
            self._log.parent.mkdir(parents=True, exist_ok=True)
            with self._log.open("a", encoding="utf-8") as f:
                f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
            if self._log.stat().st_size > MAX_BYTES or len(self._rows()) > 2 * MAX_ROWS:
                keep = self._rows()[-MAX_ROWS:]
                while len(keep) > 1 and sum(len(json.dumps(r, ensure_ascii=False)) for r in keep) > MAX_BYTES // 2:
                    keep = keep[len(keep) // 4 or 1:]
                tmp = self._log.with_suffix(".tmp")
                tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep), encoding="utf-8")
                tmp.replace(self._log)
        except OSError as e:
            self.log.warning("зміни HA: журнал не записався: %r", e)

    def _rows(self) -> list[dict]:
        """Від найстарішої; зіпсований рядок пропускається."""
        try:
            text = self._log.read_text(encoding="utf-8")
        except OSError:
            return []
        out = []
        for ln in text.splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("id") and r.get("kind") in ht.KINDS:
                out.append(r)
        return out

    def tick(self) -> dict:
        if not ht.link.configured():
            self.error = ""
            return {"changes": 0}
        ops = getattr(self.facade, "ops", None)
        if ops is not None and ops.settling():               # Home Assistant саме перезапускається
            return {"changes": 0}
        try:
            n = self.capture()
            self.error = ""
            return {"changes": n}
        except ht.HaToolError as e:                          # HA не відповідає: про це каже свій рядок огляду, тут — лише дата
            self.error = str(e)
            return {"changes": 0}

    # ---- запис самим Mozok ----
    def around(self, kind: str, cid: str, actor: str, fn, gone: bool = False):
        """Виконати запис `fn`, підписавши його зміну. До запису — звірка, щоб чужа попередня зміна не отримала цей підпис.
        Збій журналу записові не заважає."""
        key = f"{kind}:{cid}"
        with self._busy:
            self._quiet_capture()
            try:
                out = fn()
            finally:
                self._quiet_capture(actor, key)
            with self._lock:
                if gone and self._items and key in self._items:
                    self._owed[key] = (actor, self._now())
            return out

    def _quiet_capture(self, actor: str = "", only: str = "") -> None:
        try:
            self.capture(actor, only)
        except Exception as e:       # noqa: BLE001
            self.log.info("зміни HA: звірка не вдалась: %r", e)

    # ---- для вікна й агентів ----
    def describe(self, search: str = "", limit: int = SHOW) -> dict:
        words = search.lower().split()
        with self._lock:
            rows = [r for r in reversed(self._rows()) if all(w in f"{r.get('name')} {r.get('entity')}".lower() for w in words)]
            have = self._items is not None
        return {"items": [{k: r.get(k) for k in ("id", "ts", "after_ts", "what", "who", "kind", "entity", "name")} for r in rows[:limit]],
                "more": max(0, len(rows) - limit), "since": self.since, "at": self.at, "ready": have, "error": self.error}

    def _find(self, rid: str) -> dict:
        r = next((r for r in self._rows() if r["id"] == rid), None)
        if r is None:
            raise ChangesError("Такого запису вже немає.")
        return r

    def detail(self, rid: str) -> dict:
        """Що змінилось і що зробить повернення (порівняно з чинним текстом)."""
        with self._lock:
            r = self._find(rid)
        lines = diff(r.get("before"), r.get("after"))
        out = {"id": rid, "lines": lines[:MAX_DIFF], "more": max(0, len(lines) - MAX_DIFF), "undo": None, "why": ""}
        try:
            now = self._live(r)
        except (ChangesError, ht.HaToolError) as e:
            return dict(out, why=str(e))
        if (now or None) == (r.get("before") or None):
            return dict(out, why="Зараз текст саме такий, яким був до цієї зміни.")
        back = diff(now, r.get("before"))
        return dict(out, undo={"base": ht._hash(now), "delete": r.get("before") is None, "later": ht._hash(now) != ht._hash(r.get("after")),
                               "lines": back[:MAX_DIFF], "more": max(0, len(back) - MAX_DIFF)})

    def _live(self, r: dict) -> dict | None:
        """Чинний текст через API редагування; None — такого немає."""
        cid = str(r.get("cid") or "")
        if not ht.re.fullmatch(r"[A-Za-z0-9_\-]{1,120}", cid):
            raise ChangesError("Це описано в YAML без id: повернути можна лише руками у файлі.")
        cfg = ht._config(r["kind"], cid)
        if cfg is None:
            with self._lock:
                known = bool(self._items and self._items.get(f"{r['kind']}:{cid}"))
            if known:
                raise ChangesError("Це описано в YAML-пакеті: Home Assistant не дає його змінювати звідси. Текст «до» можна скопіювати.")
            return None
        return _clean(cfg)

    def restore(self, rid: str, base: str, by: str, wait: float = WAIT) -> str:
        """Повернути текст, яким він був до цієї зміни. `base` — відбиток чинного тексту, який власник бачив у вікні."""
        with self._lock:
            r = self._find(rid)
        kind, cid, want = r["kind"], str(r.get("cid") or ""), r.get("before")
        now = self._live(r)
        if ht._hash(now) != base:
            raise ChangesError("Поки ви дивились, текст змінився. Відкрийте зміну ще раз.")
        name = r.get("name") or cid
        if want is None and now is None or want is not None and want == now:
            raise ChangesError("Зараз текст саме такий, яким був до цієї зміни.")
        if want is not None:
            ht.validate(kind, want)
        try:
            eid = self.around(kind, cid, by, lambda: ht.remove(kind, cid, now) if want is None else ht.put(kind, cid, want, now, wait), want is None)
        except ht.HaToolError as e:
            if isinstance(e, ht.NotLoaded):              # той самий випадок, але словами для людини
                e = ht.NotLoaded("Home Assistant не завантажив попередній текст, тож усе лишилось, як було. Причина — в журналі Home Assistant.")
            self.facade.journal.add(by, "ha.changes.restore", False, f"{ht.KINDS[kind]} «{name}»: {e}")
            raise e from None
        text = f"{ht.KINDS[kind]} «{name}»: " + ("видалено, як і було до зміни" if want is None else "повернуто текст, яким він був до зміни")
        self.facade.journal.add(by, "ha.changes.restore", True, text, {"kind": kind, "id": cid, "entity": eid or ""})
        return text
