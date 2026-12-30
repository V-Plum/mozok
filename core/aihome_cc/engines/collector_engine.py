"""Двигун «колектор» — Behavior Analytics Фаза A. З AH-182 працює в окремому процесі (collector_proc.py);
ядро керує ним через engines/collector_client.py.

СТРІМ-двигун (не tick): переюзує будівельні блоки наявного behavior\\collector.py
(Collector/Store/read_token/константи) і крутить WS-підписку `state_changed` з
реконектом, публікуючи телеметрію (rate/written/skip/buffer) у фасад.

⚠️ Колектор ПИШЕ у стор → два колектори = дубль даних. Захист:
  1) у конфізі `engines.collector.enabled=false` ДО свідомого cutover;
  2) не-фатальний named-mutex (той самий, що й у старій задачі): якщо стара
     «AIHome Behavior Collector» ще тримає його — двигун стає в ОЧІКУВАННЯ (не пише).
Cutover: вимкнути стару задачу → перезапуск ядра → двигун підхопить стор.

Порт орхеструє цикл сам (реюз коду тонкий і стабільний: викликає coll.handle/Store),
щоб мати доступ до coll.stats для телеметрії. Старий collector.py не чіпаємо (fallback).
"""
from __future__ import annotations
import asyncio
import datetime
import importlib
import json
import os
import pathlib
import sys
import time

from .. import paths

_BEHAVIOR_DIR = str(paths.house("behavior"))
# с: за скільки зміна точно потрапляє в історію Home Assistant (recorder: commit_interval, буває до 15)
RECORDER_LAG = float(os.environ.get("MOZOK_RECORDER_LAG", 17))


def fired_late(fired, now: float | None = None) -> str | None:
    """Подія чекала в черзі (добір після розриву) — записати її справжнім часом; свіжа — None, час ставить колектор."""
    try:
        t = datetime.datetime.fromisoformat(fired)
    except (TypeError, ValueError):
        return None
    late = (time.time() if now is None else now) - t.timestamp()
    return t.astimezone(datetime.timezone.utc).isoformat(timespec="seconds") if 2 < late < 600 else None


class CollectorEngine:
    name = "collector"

    def __init__(self, facade, log):
        self.facade = facade
        self.log = log
        self._C = None
        self._mutex = None
        self.mutex_name = "AIHomeBehaviorCollector"
        self.store_dir_override = None   # для ізольованого тесту (temp-стор)
        # AH-160: пауза з застосунку. Підписка закривається; після зняття паузи пропущене дозаповнює
        # after_subscribe (до BACKFILL_MAX_SEC), довше — лише позначка розриву.
        self.pause_file = paths.STATE / "collector_pause.json"
        self._pause = self._load_pause()
        self._wake = None                # asyncio.Event у циклі двигуна
        self._loop = None
        # AH-172: налаштування збору з застосунку. Файл тримає лише ВІДМІННОСТІ від типових значень
        # collector.py; застосовуються до сталих модуля на старті й наживо (без перезапуску ядра).
        self.settings_file = self.pause_file.with_name("collector_settings.json")
        self.defaults = None             # типові значення collector.py — знімок до будь-яких змін
        self._coll = None                # живий Collector (для перечитування семантики й скидання кешу правил)

    def _load_pause(self):
        try:
            d = json.loads(self.pause_file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) and d.get("paused") else None
        except (OSError, ValueError):
            return None

    def pause_info(self):
        """None — працює; інакше {"paused": True, "by", "at"}."""
        return dict(self._pause) if self._pause else None

    def set_pause(self, on: bool, by: str = "") -> None:
        """Потокобезпечно: кличуть з HTTP-потоку."""
        self._pause = {"paused": True, "by": by, "at": time.time()} if on else None
        try:
            self.pause_file.parent.mkdir(parents=True, exist_ok=True)
            self.pause_file.write_text(json.dumps(self._pause or {"paused": False}), encoding="utf-8")
        except OSError as e:
            self.log.warning("колектор: не вдалося зберегти стан паузи: %s", e)
        self.log.info("колектор: %s (%s)", "пауза" if on else "паузу знято", by)
        if self._loop and self._wake:
            try:
                self._loop.call_soon_threadsafe(self._wake.set)
            except RuntimeError:         # цикл уже закрито (ядро зупиняється) — стан збережено у файлі
                pass

    async def _hold(self, stop, coll) -> None:
        """Чекати, поки паузу знімуть (або ядро зупиняють)."""
        coll.live = False
        try:
            coll.store.flush()
        except Exception:
            pass
        self.facade.update_engine(self.name, {"health": "paused", "last_error": None})
        while self._pause and not stop.is_set():
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass

    def _load(self):
        if self._C is None:
            if _BEHAVIOR_DIR not in sys.path:
                sys.path.insert(0, _BEHAVIOR_DIR)
            self._C = importlib.import_module("collector")
        return self._C

    # ---- налаштування збору (AH-172) ----
    @staticmethod
    def snapshot(C) -> dict:
        """Те, що можна міняти з застосунку, у вигляді простих типів."""
        return {"roles": sorted(getattr(C, "IN_ROLES", []) or []),
                "extra_domains": sorted(getattr(C, "EXTRA_STATE_DOMAINS", []) or []),
                "retention_days": getattr(C, "RETENTION_DAYS", None),
                "bands": dict(getattr(C, "BANDS", {}) or {})}

    def module(self):
        """Модуль колектора зі знімком типових значень; None — колектор недоступний."""
        try:
            C = self._load()
        except Exception as e:           # noqa: BLE001
            self.log.warning("колектор: модуль не завантажився: %r", e)
            return None
        if self.defaults is None:
            self.defaults = self.snapshot(C)
            self.mutex_name = getattr(C, "MUTEX", self.mutex_name)
        return C

    def saved_settings(self) -> dict:
        try:
            d = json.loads(self.settings_file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def apply_settings(self, d: dict, save: bool = True) -> dict:
        """Поставити значення в сталі модуля й скинути кеш правил. Потокобезпечно: присвоєння атомарні,
        кеш правил колектор будує заново на наступній події. Нічого не видаляє й не перечитує з диска."""
        C = self.module()
        if C is None:
            return {}
        if "roles" in d:
            C.IN_ROLES = set(d["roles"])
        if "extra_domains" in d:
            C.EXTRA_STATE_DOMAINS = set(d["extra_domains"])
        if d.get("retention_days"):
            C.RETENTION_DAYS = int(d["retention_days"])
        if "bands" in d and hasattr(C, "BANDS"):
            C.BANDS.update({k: float(v) for k, v in d["bands"].items() if k in C.BANDS})
        coll = self._coll
        if coll is not None:
            for cache in ("_rules", "_why"):
                try:
                    getattr(coll, cache).clear()
                except AttributeError:
                    pass
        now = self.snapshot(C)
        if save:
            diff = {k: v for k, v in now.items() if v != self.defaults.get(k)}
            try:
                self.settings_file.parent.mkdir(parents=True, exist_ok=True)
                self.settings_file.write_text(json.dumps(diff, ensure_ascii=False), encoding="utf-8")
            except OSError as e:
                self.log.warning("колектор: не вдалося зберегти налаштування: %s", e)
        return now

    def reload_semantics(self) -> int | None:
        """Перечитати модель будинку (зони й ролі сутностей) без перезапуску. None — колектор не працює."""
        coll, C = self._coll, self._C
        if coll is None or C is None:
            return None
        coll.sem = C.load_semantics()    # одне присвоєння: потік подій бачить або старе, або нове ціле
        for cache in ("_rules", "_why"):
            try:
                getattr(coll, cache).clear()
            except AttributeError:
                pass
        self.log.info("колектор: семантику перечитано (%d сутностей)", len(coll.sem))
        return len(coll.sem)

    def _acquire_mutex(self) -> bool:
        """Не-фатальний: True якщо ми власники стору (можна писати), False якщо зайнято."""
        try:
            import ctypes
            h = ctypes.windll.kernel32.CreateMutexW(None, False, self.mutex_name)
            if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                return False
            self._mutex = h
            return True
        except Exception:
            return True  # поза Windows не блокуємо

    async def run(self, stop: asyncio.Event):
        C = self.module() or self._load()
        saved = self.saved_settings()
        if saved:
            self.apply_settings(saved, save=False)
            self.log.info("колектор: застосовано налаштування з застосунку: %s", ", ".join(sorted(saved)))
        if self.store_dir_override:
            C.STORE_DIR = self.store_dir_override
        if not self._acquire_mutex():
            self.log.warning("колектор: стору тримає стара задача (mutex) — двигун в ОЧІКУВАННІ (без запису)")
            self.facade.update_engine(self.name, {
                "health": "standby", "last_error": "стара задача тримає стор-mutex"})
            await stop.wait()
            return

        # AH-182: перезапуск процесу триває секунди — дочитувати й такі короткі розриви (скрипт починав із хвилини).
        C.BACKFILL_MIN_SEC = min(getattr(C, "BACKFILL_MIN_SEC", 0), 0)
        coll = self._coll = C.Collector()
        fetch = coll.fetch_history

        def fetch_committed(token, since, until):
            """HA пише історію пачками: спитати відразу — свіжого там ще немає. Нові події тим часом чекають у сокеті."""
            while time.time() < until + RECORDER_LAG:
                if stop.is_set():                    # last_event лишається старим — добере наступний старт
                    raise asyncio.CancelledError
                time.sleep(0.2)
            return fetch(token, since, until)
        coll.fetch_history = fetch_committed
        token = C.read_token()
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        # AH-97: реєстр (відсікти телефони, імена «хто») — до підписки; без нього розширений скоуп вимкнено
        if not await asyncio.to_thread(coll.refresh_registry):
            self.log.warning("колектор: реєстр HA недоступний — розширений скоуп вимкнено до наступної спроби")
        self.log.info("колектор: стартував (semantics=%d, energy-scope=%d)",
                      len(coll.sem), len(C.ENERGY))
        periodic = asyncio.create_task(self._periodic(C, coll, stop))
        backoff = 2
        try:
            while not stop.is_set():
                if self._pause:
                    await self._hold(stop, coll)
                    continue
                try:
                    import websockets
                    async with websockets.connect(C.HA_WS, max_size=None) as ws:
                        await ws.recv()
                        await ws.send(json.dumps({"type": "auth", "access_token": token}))
                        auth = json.loads(await ws.recv())
                        if auth.get("type") != "auth_ok":
                            self.log.warning("колектор: auth failed")
                            await asyncio.sleep(30); continue
                        await ws.send(json.dumps({"id": 1, "type": "subscribe_events",
                                                  "event_type": "state_changed"}))
                        sub = json.loads(await ws.recv())
                        if sub.get("id") != 1 or not sub.get("success"):   # AH-136: was not checked
                            raise RuntimeError(f"subscribe_events rejected: {sub}")
                        self.log.info("колектор: підписано state_changed")
                        self.facade.update_engine(self.name, {"health": "ok", "last_error": None})
                        backoff = 2
                        # AH-136: live=True + добір пропущеного з recorder (розрив або простій ядра)
                        note = await coll.after_subscribe(token)
                        if note:
                            self.log.info("колектор: %s", note)
                        async for raw in ws:
                            if stop.is_set() or self._pause:
                                break
                            msg = json.loads(raw)
                            if msg.get("type") != "event":
                                continue
                            coll.last_event_ts = time.time()
                            d = msg["event"]["data"]
                            eid = d.get("entity_id")
                            ns = d.get("new_state") or {}
                            os_ = d.get("old_state") or {}
                            if eid:
                                coll.ts_override = fired_late(msg["event"].get("time_fired"))
                                try:
                                    coll.handle(eid, ns.get("state"), os_.get("state"),
                                                ns.get("attributes") or {}, ns.get("context"))
                                finally:
                                    coll.ts_override = None
                except Exception as e:
                    coll.live = False   # AH-136: heartbeat не повторює кеш, поки немає потоку
                    if stop.is_set():
                        break
                    self.log.warning("колектор: WS error %r — reconnect за %ss", e, backoff)
                    self.facade.update_engine(self.name, {"health": "reconnecting",
                                                          "last_error": repr(e)})
                    try:
                        coll.store.flush()
                    except Exception:
                        pass
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=backoff)
                    except asyncio.TimeoutError:
                        pass
                    backoff = min(backoff * 2, 60)
        finally:
            periodic.cancel()
            try:
                coll.store.flush()
                coll.save_seen()         # AH-182: після скидання — щоб після перезапуску не дочитувати вже записане
                coll.save_last_event()
            except Exception:
                pass
            self.log.info("колектор: зупинено")

    async def _periodic(self, C, coll, stop):
        coll.store.guard()
        last_in = 0
        last_t = time.time()
        last_maint = 0.0
        last_poll = last_sweep = 0.0   # AH-97: опитування завершених подій Frigate
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=C.FLUSH_SEC)
            except asyncio.TimeoutError:
                pass
            if stop.is_set():
                break
            coll.heartbeat()
            now = time.time()
            if now - last_poll > C.FRIGATE_POLL_SEC and not self._pause:
                sweep = now - last_sweep > C.FRIGATE_SWEEP_SEC
                win = C.FRIGATE_SWEEP_WINDOW_SEC if sweep else C.FRIGATE_WINDOW_SEC
                try:
                    coll.add_frigate(await asyncio.to_thread(coll.fetch_frigate, win))
                except Exception as e:
                    self.log.warning("колектор: Frigate poll %r", e)
                last_poll = now
                if sweep:
                    last_sweep = now
            coll.store.flush()
            coll.save_seen()   # після flush — інакше при падінні між ними подія загубиться
            coll.save_last_event()   # AH-136: час останньої події — для добору після простою
            rate = round((coll.stats["in"] - last_in) / max(1e-6, now - last_t), 2)
            last_in, last_t = coll.stats["in"], now
            self.facade.update_engine(self.name, {"telemetry": {
                "events_in": coll.stats["in"],
                "written": coll.stats["written"],
                "in_per_sec": rate,
                "skip_scope": coll.stats["skip_scope"],
                "skip_band": coll.stats.get("skip_band", 0),
                "skip_dup": coll.stats.get("skip_dup", 0),
                "skips": dict(getattr(coll, "skips", {}) or {}),
                "people": coll.stats.get("people", 0),
                "frigate": coll.stats.get("frigate", 0),
                "frigate_err": coll.stats.get("frigate_err", 0),
                "extra": coll.stats.get("extra", 0),
                "backfilled": coll.stats.get("backfilled", 0),
                "gaps": coll.stats.get("gaps", 0),
                "live": coll.live,
                "paused": bool(self._pause),
                "disk_paused": bool(getattr(coll.store, "paused", False)),
                "dropped": int(getattr(coll.store, "dropped", 0)),
                "buffer": len(coll.store.buf),
            }})
            if now - last_maint > C.MAINT_SEC:
                coll.store.guard()
                try:
                    await asyncio.to_thread(coll.refresh_registry)
                except Exception as e:
                    self.log.warning("колектор: registry refresh %r", e)
                last_maint = now
                self.log.info("колектор stats: %s", coll.stats)
