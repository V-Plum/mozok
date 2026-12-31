"""Журнал змін автоматизацій, скриптів і сцен Home Assistant (AH-205): що змінилось, хто змінив, повернути як було.

Раз на TICK секунд Mozok питає Home Assistant одним з'єднанням WebSocket, які тексти зараз діють, і порівнює їхні відбитки з
тими, що пам'ятає. Сам текст для журналу береться лише з джерела, яке можна редагувати (REST config): по WebSocket
Home Assistant віддає вже розгорнуте — blueprint підставлено, `!secret` розкрито. Тому:
- описане в YAML-пакетах видно як «змінилось те й те поле», без тексту: зберігати чужі секрети Mozok не повинен;
- тексти після першого запуску дочитуються поступово (RESOLVE за раз); зміна, що сталась раніше, попереднього тексту не має.

Власний запис Mozok журнал вносить сам (`write`): хто, що було і що стало відомо напевно, вгадувати за часом не треба. Для
решти автор невідомий: Home Assistant не каже, яка людина чи програма переписала текст.

Повернення — дія власника: чинний текст звіряється з тим, який він бачив, новий перевіряє сам Home Assistant, стара
версія лягає в `ha_backups`, а якщо текст не завантажився — усе повертається назад (ha_tools.put).

Чого тут немає: знімка всіх файлів configuration.yaml — їх Home Assistant своїм API не віддає.
"""
from __future__ import annotations
import difflib
import hashlib
import json
import pathlib
import re
import threading
import time
import uuid

from . import ha_tools as ht, paths
from .engines.base import Engine

_CURRENT = paths.STATE / "ha_changes.json"
_LOG = paths.STATE / "ha_changes.jsonl"
TICK = 600
VERSION = 2
MAX_ROWS = 3000              # стільки змін зберігаємо; старіші зникають, коли назбирається вдвічі більше байтів чи рядків
MAX_BYTES = 20 * 2 ** 20
RESOLVE = 10                 # скільки ще не бачених текстів дочитуємо за одну звірку: кожен — окремий запит до Home Assistant
READ = 20                    # скільки змінених чи зниклих перевіряємо за раз; решта почекає наступної звірки
SAVE_EVERY = 3600
SHOW = 60
MAX_DIFF = 300
WAIT = 12
OWED = 7 * 86400             # скільки чекаємо, поки знайдеться запис Mozok із невідомим підсумком: зламаний поруч пакет може не дати перечитати файли днями


class ChangesError(Exception):
    """Текст для людини."""


def _clean(cfg: dict | None) -> dict | None:
    return None if cfg is None else {k: v for k, v in cfg.items() if k != "id"}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def diff(before: dict | None, after: dict | None) -> list[str]:
    """Рядки «−/+» без службових заголовків; позначка @@ відділяє шматки."""
    a, b = (ht._dump(x).splitlines() if x else [] for x in (before, after))
    out = ["@@" if x.startswith("@@") else x for x in list(difflib.unified_diff(a, b, lineterm="", n=2))[2:]]
    return out[1:] if out[:1] == ["@@"] else out


class HaChanges(Engine):
    """Запам'ятоване про кожну: kind, id, entity, name; seen — відбиток чинного (WebSocket); config — текст із джерела або None
    (ще не прочитано); yaml — описано у файлі, текст не зберігаємо, parts — відбитки полів; miss — скільки звірок її не видно;
    ghost — Home Assistant показує лише слід у реєстрі; gone — слід лишився після видалення, яке вже записано."""
    name = "ha_changes"

    def __init__(self, facade, log, current: pathlib.Path = _CURRENT, journal: pathlib.Path = _LOG, now=time.time):
        super().__init__(facade, log, TICK)
        self._file, self._log, self._now = current, journal, now
        self._lock = threading.RLock()            # дані; мережі під ним немає
        self._busy = threading.RLock()            # звірка й запис самим Mozok — одне за одним; береться раніше за _lock
        self._owed: dict[str, tuple[str, str, float]] = {}      # запис Mozok із невідомим підсумком: хто, відбиток, коли
        self._dropped: dict[str, float] = {}      # щойно видалене Mozok: Home Assistant ще трохи його показує
        self.error = ""
        try:
            raw = json.loads(current.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("v") != VERSION or not isinstance(raw.get("items"), dict):
                raise ValueError
        except (OSError, ValueError):
            raw = {}
        self._items: dict[str, dict] | None = raw.get("items")      # None — ще не бачили: перше читання — відлік, не зміни
        self.since: float | None = raw.get("since")
        self.at: float | None = raw.get("at")
        if isinstance(raw.get("owed"), dict):
            self._owed = {k: tuple(v) for k, v in raw["owed"].items() if isinstance(v, list) and len(v) == 3 and isinstance(v[2], (int, float))}
        self._home: list[str] = raw.get("home") or []     # відбитки адреси й місця: інший Home Assistant — новий відлік
        self._saved = 0.0
        self._refused = ""                                # чому Home Assistant не віддає тексти для редагування
        if not raw and journal.exists():                  # рядки попередньої версії журналу могли містити розкриті секрети пакетів
            self._rewrite(self._rows())

    # ---- читання з Home Assistant ----
    def _look(self) -> tuple[dict[str, dict], list[str]] | None:
        """Що зараз є: ({ключ: {kind, id, entity, name, seen, parts, ghost, off}}, відбитки дому). None — порівнювати не можна."""
        conf = ht._api("GET", "/api/config")
        if not isinstance(conf, dict) or conf.get("state") != "RUNNING" or conf.get("recovery_mode") or conf.get("safe_mode"):
            return None
        reg = {e["entity_id"]: e for e in ht._ws({"type": "config/entity_registry/list"})[0] or []}
        rows = {s["entity_id"]: s for s in ht._states() if s["entity_id"].split(".")[0] in ht.KINDS}
        asked = [e for e in rows if not e.startswith("scene.")]
        got = dict(zip(asked, ht._ws(*[{"type": e.split(".")[0] + "/config", "entity_id": e} for e in asked]) if asked else []))
        out = {}
        for eid in [*rows, *(e for e in reg if e not in rows and e.split(".")[0] in ht.KINDS and reg[e].get("disabled_by"))]:
            kind, a, r = eid.split(".")[0], (rows.get(eid) or {}).get("attributes") or {}, reg.get(eid) or {}
            uid = str((a.get("id") if kind != "script" else None) or r.get("unique_id") or (eid.split(".", 1)[1] if kind == "script" else ""))
            if kind == "scene" and (not uid or r and r.get("platform") != "homeassistant"):      # сцени інших інтеграцій свого тексту не мають
                continue
            cfg = got.get(eid)
            cfg = _clean(cfg.get("config")) if isinstance(cfg, dict) and isinstance(cfg.get("config"), dict) else None
            out[f"{kind}:{uid or eid}"] = {
                "kind": kind, "id": uid, "entity": eid, "name": ht._title(cfg) if cfg else str(a.get("friendly_name") or r.get("name") or r.get("original_name") or eid)[:120],
                "seen": ht._hash(cfg), "parts": {k: ht._hash(v) for k, v in (cfg or {}).items()},
                "ghost": bool(a.get("restored")) and cfg is None, "off": eid not in rows}
        place = _digest(f"{conf.get('latitude')},{conf.get('longitude')}") if conf.get("latitude") is not None else ""
        return out, [x for x in (_digest(str(getattr(ht.link, "url", str)())), place) if x]

    @staticmethod
    def _source(it: dict) -> dict | None:
        """Текст, який можна редагувати; None — такого немає (описано у файлі або видалено). HA мовчить — HaToolError."""
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,120}", it["id"]):
            return None
        return _clean(ht._config(it["kind"], it["id"]))

    # ---- порівняння ----
    def capture(self) -> int:
        """Звірити з Home Assistant і записати зміни; повертає, скільки їх."""
        with self._busy:
            got = self._look()
            if got is None:
                return 0
            look, home = got
            t = round(self._now(), 1)
            self._refused = ""
            if self._items is None or self._home and not set(self._home) & set(home):
                fresh = {k: self._blank(s) for k, s in look.items()}
                self._resolve(fresh, look)
                with self._lock:
                    self._items, self.since, self.at, self._home, self._owed, self._dropped = fresh, t, t, home, {}, {}
                    self._save()
                return 0
            items = {k: dict(v) for k, v in self._items.items()}
            rows = self._compare(items, look, t)
            self._resolve(items, look)
            for r in rows:
                r["after_ts"] = self.at              # коли востаннє звіряли: зміна сталась між цими миттями
            return self._commit(items, rows, t, home)

    def _commit(self, items: dict, rows: list[dict], t: float, home: list[str] | None = None) -> int:
        """Спершу журнал, потім пам'ять: не записалось — наступна звірка знайде ту саму різницю ще раз."""
        with self._lock:
            if rows and not self._append(rows):
                raise ChangesError("Журнал змін не записується: перевірте місце на диску.")
            for r in rows:
                if r["who"]:                     # підпис використано
                    self._owed.pop(f"{r['kind']}:{r['cid']}", None)
            moved = items != self._items
            self._items, self.at, self._home = items, t, home or self._home
            if rows or moved or t - self._saved >= SAVE_EVERY:
                self._save()
        return len(rows)

    @staticmethod
    def _blank(s: dict) -> dict:
        return {**{k: s[k] for k in ("kind", "id", "entity", "name", "seen", "parts")}, "config": None, "yaml": False, "ghost": s["ghost"], "miss": 0, "read": 0}

    def _resolve(self, items: dict, look: dict) -> None:
        """Дочитати тексти, яких ще не бачили, і по колу перечитати сцени: їхнього тексту WebSocket не віддає."""
        todo = [k for k, it in items.items() if it["config"] is None and not it["yaml"] and not it["ghost"] and k in look]
        for key in sorted(todo, key=lambda k: items[k]["read"])[:RESOLVE]:
            it = items[key]
            try:
                cfg = self._source(it)
            except ht.Refused as e:                      # лише цей: решта має свою чергу, а він — у кінець
                self._refused = str(e)
                it["read"] = self._now()
                continue
            except ht.HaToolError:
                return
            it.update(config=cfg, yaml=cfg is None, read=self._now())
            if cfg is not None and it["seen"] and ht._hash(cfg) != it["seen"] and "use_blueprint" not in cfg:      # blueprint у джерелі не розгорнуто: відрізняється завжди
                it["loose"] = True                       # прочитане — не те, що діє: файл могли змінити, а перечитати ще ні

    def _compare(self, items: dict, look: dict, t: float) -> list[dict]:
        """Нові рядки; `items` міняється. Тексту не віддали (Refused) — рядок без тексту; мовчання — вся звірка наступного разу."""
        rows, left = [], [READ]
        self._owed = {k: v for k, v in self._owed.items() if t - v[2] < (OWED if v[1] != ht._hash(None) else 3 * TICK)}      # пізніше видалення могло бути вже чиїмось іншим
        self._dropped = {k: v for k, v in self._dropped.items() if t - v < 3 * TICK}

        def source(it):
            if left[0] <= 0:
                raise ht.HaToolError("досить на цей раз")
            left[0] -= 1
            return self._source(it)

        def kept(it):                                    # (чи відповів, текст)
            try:
                return True, source(it)
            except ht.Refused as e:
                self._refused = str(e)
                return False, None
        live = {s["kind"] for s in look.values() if s["seen"] or s["kind"] == "scene"}
        scenes = sorted((k for k, it in items.items() if it["kind"] == "scene" and it["config"] is not None and k in look), key=lambda k: items[k]["read"])[:RESOLVE]
        for key, s in look.items():
            it = items.get(key)
            try:
                if it is None:
                    if s["ghost"] or s["off"]:           # слід у реєстрі чи вимкнене там: запам'ятати, але це не поява
                        items[key] = dict(self._blank(s), **({"gone": True} if key in self._dropped else {}))
                        continue
                    told, cfg = kept(s)
                    if told and cfg is None and key in self._dropped:
                        continue
                    new = dict(self._blank(s), config=cfg, yaml=told and cfg is None, read=t)
                    rows.append(self._row(new, "created", None, cfg, t, unread=not told))
                    items[key] = new
                    continue
                if s["ghost"] and not it["ghost"]:
                    continue                             # зникла: нижче
                it.update(entity=s["entity"], name=s["name"] if s["seen"] or it["kind"] == "scene" else it["name"], miss=0)
                if s["ghost"] or s["off"]:
                    continue
                if it["ghost"]:                          # слід ожив: після записаного видалення — поява, інакше просто вперше бачимо
                    told, cfg = kept(s) if it.get("gone") else (True, None)      # спершу прочитати: не вийде — лишиться слідом до наступного разу
                    back = it.pop("gone", False)
                    it.update(self._blank(s))
                    if back:
                        it.update(config=cfg, yaml=told and cfg is None, read=t)
                        rows.append(self._row(it, "created", None, cfg, t, unread=not told))
                    continue
                if it["kind"] == "scene":
                    if key not in scenes:
                        continue
                elif not s["seen"] or it["seen"] == s["seen"]:
                    continue
                told, cfg = kept(it)
                if not told and it["kind"] == "scene":
                    it["read"] = t
                    continue
                if cfg is None:                          # описано у файлі чи тексту не віддали: лише назви полів
                    parts = sorted(k for k in {*it["parts"], *s["parts"]} if it["parts"].get(k) != s["parts"].get(k))
                    if it["kind"] != "scene" and parts:
                        blind = not told and it["config"] is not None      # попередній текст відомий: повернути можна, щойно Home Assistant віддасть чинний
                        rows.append(self._row(dict(it, yaml=told), "changed", it["config"] if blind else None, None, t, parts=parts, unread=not told and not blind, blind=s["seen"] if blind else ""))
                    it.update(config=None, yaml=told and (it["kind"] != "scene" or it["yaml"]), seen=s["seen"], parts=s["parts"], read=t)
                    continue
                if it["config"] is None or it.get("loose") and ht._hash(it["config"]) == ht._hash(cfg):
                    rows.append(self._row(it, "changed", None, cfg, t, unread=True))
                elif ht._hash(it["config"]) != ht._hash(cfg):
                    rows.append(self._row(it, "changed", it["config"], cfg, t))
                it.pop("loose", None)
                it.update(config=cfg, yaml=False, seen=s["seen"], parts=s["parts"], read=t)
            except ht.HaToolError:                       # не відповів чи досить на цей раз: порівняємо наступного
                if left[0] > 0:
                    raise
        for key in [k for k, it in items.items() if not it["ghost"] and (k not in look or look[k]["ghost"])]:
            it = items[key]
            try:
                told, cfg = kept(it) if not it["yaml"] else (True, None)
            except ht.HaToolError:
                if left[0] > 0:
                    raise
                continue
            if cfg is not None:                          # текст на місці, просто зараз не діє
                if it["config"] is not None and ht._hash(it["config"]) != ht._hash(cfg):
                    rows.append(self._row(it, "changed", it["config"], cfg, t))
                it.update(config=cfg, read=t)
                continue
            if it["config"] is None or not told:         # із файла: Home Assistant міг не прочитати пакет лише на мить
                if it["kind"] not in live:
                    continue
                it["miss"] += 1
                if it["miss"] < 2:
                    continue
            rows.append(self._row(it, "deleted", it["config"], None, t, unread=not it["yaml"] and it["config"] is None))
            if key in look:
                items[key] = dict(self._blank(look[key]), gone=True)
            else:
                del items[key]
        return rows

    def _row(self, it: dict, what: str, before, after, t: float, who: str = "", parts=(), unread: bool = False, blind: str = "") -> dict:
        owed = self._owed.get(f"{it['kind']}:{it['id']}")
        if not who and owed and owed[1] == ht._hash(after) and (after is not None or what == "deleted"):
            who = owed[0]
        return {"id": uuid.uuid4().hex[:12], "ts": t, "what": what, "who": who, "kind": it["kind"], "cid": it["id"], "entity": it["entity"], "name": it["name"],
                "before": before, "after": after, "home": self._home, **({"yaml": True} if it.get("yaml") else {}), **({"parts": list(parts)} if parts else {}), **({"unread": True} if unread else {}), **({"blind": blind} if blind else {})}

    def _save(self) -> None:
        tmp = self._file.with_suffix(".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"v": VERSION, "since": self.since, "at": self.at, "home": self._home, "owed": self._owed, "items": self._items}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
            self._saved = self._now()
        except OSError as e:
            self.log.warning("зміни HA: стан не записався: %r", e)

    def _append(self, rows: list[dict]) -> bool:
        try:
            self._log.parent.mkdir(parents=True, exist_ok=True)
            torn = False
            if self._log.exists() and self._log.stat().st_size:
                with self._log.open("rb") as f:
                    f.seek(-1, 2)
                    torn = f.read(1) != b"\n"        # останній рядок обірвано (зникло живлення): новий не має до нього приклеїтись
            with self._log.open("a", encoding="utf-8", newline="\n") as f:
                f.write(("\n" if torn else "") + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        except OSError as e:
            self.log.warning("зміни HA: журнал не записався: %r", e)
            return False
        try:
            if self._log.stat().st_size > MAX_BYTES or len(self._rows()) > 2 * MAX_ROWS:
                keep = self._rows()[-MAX_ROWS:]
                while len(keep) > 1 and sum(len(json.dumps(r, ensure_ascii=False).encode()) for r in keep) > MAX_BYTES // 2:
                    keep = keep[len(keep) // 4 or 1:]
                self._rewrite(keep)
        except OSError as e:
            self.log.warning("зміни HA: журнал не скоротився: %r", e)
        return True

    def _rewrite(self, rows: list[dict]) -> None:
        tmp = self._log.with_suffix(".tmp")
        try:
            tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
            tmp.replace(self._log)
        except OSError as e:
            self.log.warning("зміни HA: журнал не переписався: %r", e)

    def _rows(self) -> list[dict]:
        """Від найстарішої; зіпсований рядок пропускається."""
        try:
            text = self._log.read_text(encoding="utf-8", errors="replace")      # обірваний посеред літери рядок не заважає решті
        except OSError:
            return []
        out = []
        for ln in text.split("\n"):              # не splitlines: у текстах трапляється U+2028, для нього це теж кінець рядка
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("id") and "home" in r and r.get("kind") in ht.KINDS:      # без home — рядок першої версії журналу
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
            self.error = f"Тексти автоматизацій недоступні, тож видно лише, що саме змінилось. {self._refused}" if self._refused else ""
            return {"changes": n}
        except (ht.HaToolError, ChangesError) as e:          # картка покаже, коли звіряли востаннє і що завадило
            self.error = str(e)
            return {"changes": 0}

    # ---- запис самим Mozok ----
    def write(self, kind: str, cid: str, actor: str, old: dict | None, new: dict | None, fn):
        """Виконати запис `fn` (old → new; None — немає) і внести його в журнал від імені `actor`. Чужа зміна, якої журнал
        ще не бачив, стає окремим рядком без підпису. Збій журналу записові не заважає."""
        key = f"{kind}:{cid}"
        with self._busy:
            try:
                out = fn()
            except ht.HaToolError as e:                      # решта відмов — нічого не записано або повернуто, як було
                if isinstance(e, ht.Unsure):
                    self._owe(key, actor, new)
                raise
            except Exception:                                # чи записалось — невідомо: як знайдеться саме цей текст, автор відомий
                self._owe(key, actor, new)
                raise
            try:
                self._own(key, kind, cid, actor, _clean(old), _clean(new), out)
            except Exception as e:       # noqa: BLE001
                self._owe(key, actor, new)
                self.log.warning("зміни HA: запис Mozok у журнал не потрапив: %r", e)
            return out

    def _owe(self, key: str, actor: str, new: dict | None) -> None:
        with self._lock:
            self._owed[key] = (actor, ht._hash(_clean(new)), self._now())
            if self._items is not None:
                self._save()

    def _own(self, key: str, kind: str, cid: str, actor: str, old, new, eid) -> None:
        if new is not None:                                  # Home Assistant міг зберегти текст трохи інакше
            new = _clean(ht._config(kind, cid)) or new
        t = round(self._now(), 1)
        items = {k: dict(v) for k, v in (self._items or {}).items()}
        was = items.get(key)
        it = dict(was or {"kind": kind, "id": cid, "entity": f"{kind}.{cid}", "name": "", "parts": {}, "miss": 0}, yaml=False, ghost=False)
        it.pop("gone", None)
        it.pop("loose", None)
        it.update(name=ht._title(new or old or {}), **({"entity": eid} if new is not None and isinstance(eid, str) and eid.startswith(kind + ".") else {}))
        rows = []
        if old is not None and self._items is not None and (was is None or was["config"] is not None and ht._hash(was["config"]) != ht._hash(old)):
            rows.append(self._row(it, "changed" if was else "created", was["config"] if was else None, old, t))
        rows.append(self._row(it, "deleted" if new is None else "changed" if old is not None else "created", old, new, t, actor))
        for r in rows:
            r["after_ts"] = self.at if not r["who"] else None
        if new is None:
            items.pop(key, None)
            self._dropped[key] = t
        else:
            items[key] = dict(it, config=new, seen="", read=t)      # відбиток чинного побачить наступна звірка
        with self._lock:
            if not self._append(rows):
                raise OSError("журнал")
            self._owed.pop(key, None)
            if self._items is not None:
                self._items = items
                self._save()

    # ---- для вікна й агентів ----
    def describe(self, search: str = "", limit: int = SHOW) -> dict:
        words = search.lower().split()
        with self._lock:
            rows = [r for r in reversed(self._rows()) if all(w in f"{r.get('name')} {r.get('entity')}".lower() for w in words)]
            have = self._items is not None
        return {"items": [{k: r.get(k) for k in ("id", "ts", "after_ts", "what", "who", "kind", "entity", "name")} for r in rows[:limit]],
                "more": max(0, len(rows) - limit), "since": self.since, "at": self.at, "ready": have, "error": self.error}

    def _find(self, rid: str) -> dict:
        with self._lock:
            r = next((r for r in self._rows() if r["id"] == rid), None)
        if r is None:
            raise ChangesError("Такого запису вже немає.")
        return r

    def _barred(self, r: dict) -> str:
        """Чому цю зміну не повернути звідси; порожньо — можна."""
        if r.get("yaml"):
            return "Це описано у файлі YAML: текст Mozok не зберігає, бо там бувають паролі, і повернути його можна лише у файлі."
        if r.get("unread"):
            return "Попереднього тексту Mozok не має: повернути нічого."
        if r.get("home") and self._home and not set(r["home"]) & set(self._home):
            return "Ця зміна — з іншого Home Assistant."
        return ""

    def detail(self, rid: str) -> dict:
        """Що змінилось і що зробить повернення (порівняно з чинним текстом)."""
        r = self._find(rid)
        lines = [] if r.get("unread") or r.get("blind") else diff(r.get("before"), r.get("after"))
        out = {"id": rid, "lines": lines[:MAX_DIFF], "more": max(0, len(lines) - MAX_DIFF), "undo": None, "why": self._barred(r),
               "parts": [str(x) for x in r.get("parts") or []]}
        if out["why"]:
            return out
        try:
            now = self._live(r)
        except (ChangesError, ht.HaToolError) as e:
            return dict(out, why=str(e))
        if now == r.get("before"):
            return dict(out, why="Зараз текст саме такий, яким був до цієї зміни.")
        back = diff(now, r.get("before"))
        if r.get("blind"):                       # тексту «після» немає: новіші зміни видно з відбитка чинного
            with self._lock:
                later = (self._items or {}).get(f"{r['kind']}:{r.get('cid')}", {}).get("seen") != r["blind"]
        else:
            later = ht._hash(now) != ht._hash(r.get("after"))
        return dict(out, undo={"base": ht._hash(now), "delete": r.get("before") is None, "later": later,
                               "lines": back[:MAX_DIFF], "more": max(0, len(back) - MAX_DIFF)})

    def _live(self, r: dict) -> dict | None:
        """Чинний текст через API редагування; None — такого немає."""
        cfg = self._source({"kind": r["kind"], "id": str(r.get("cid") or "")})
        if cfg is None:
            with self._lock:
                it = (self._items or {}).get(f"{r['kind']}:{r.get('cid')}") or {}
            if it.get("yaml"):                   # відтоді її перенесли у файл: запис звідси зробив би другу з тим самим id
                raise ChangesError("Тепер це описано у файлі YAML: повернути можна лише там.")
            if it and not it.get("ghost"):
                raise ChangesError("Тексту для редагування вже немає: видалено чи перенесено у файл YAML. Якщо щойно видалено, спробуйте після наступної звірки.")
        return cfg

    def restore(self, rid: str, base: str, by: str, wait: float = WAIT) -> str:
        """Повернути текст, яким він був до цієї зміни. `base` — відбиток чинного тексту, який власник бачив у вікні."""
        r = self._find(rid)
        why = self._barred(r)
        if why:
            raise ChangesError(why)
        kind, cid, want = r["kind"], str(r.get("cid") or ""), r.get("before")
        now = self._live(r)
        if ht._hash(now) != base:
            raise ChangesError("Поки ви дивились, текст змінився. Відкрийте зміну ще раз.")
        if want == now:
            raise ChangesError("Зараз текст саме такий, яким був до цієї зміни.")
        name = r.get("name") or cid
        if want is not None:
            ht.validate(kind, want)
        try:
            eid = self.write(kind, cid, by, now, want, lambda: ht.remove(kind, cid, now) if want is None else ht.put(kind, cid, want, now, wait))
        except ht.HaToolError as e:
            if isinstance(e, ht.NotLoaded):              # той самий випадок, але словами для людини
                e = ht.NotLoaded("Home Assistant не завантажив попередній текст, тож усе лишилось, як було. Причина — в журналі Home Assistant.")
            elif isinstance(e, ht.Stale):
                e = ChangesError("Поки ви дивились, текст змінився. Відкрийте зміну ще раз.")
            self.facade.journal.add(by, "ha.changes.restore", False, f"{ht.KINDS[kind]} «{name}»: {e}")
            raise e from None
        text = f"{ht.KINDS[kind]} «{name}»: " + ("видалено, як і було до зміни" if want is None else "повернуто текст, яким він був до зміни")
        self.facade.journal.add(by, "ha.changes.restore", True, text, {"kind": kind, "id": cid, "entity": eid if want is not None else ""})
        return text
