"""Повернення сутностей після перезапуску (AH-290): скільки кого чекати, чого навчились із минулих прогонів, очікування й стабілізація."""
from __future__ import annotations
from collections import Counter
import json

from .ha_groups import group, key_of, owners, usual
from .ha_ops_base import KEEP_TIMES, MAX_LEARNED, OpsError, QUIET, UNSURE, WAIT, _Stop, _mins


class Settle:
    """Частина HaOps: очікування й стабілізація після дії."""

    def _typical(self, kind: str, entity: str) -> float | None:
        """Скільки цій сутності зазвичай треба, щоб повернутись після такого прогону: медіана вдалих разів.
        None — нічого не відомо. Більше за settle_max — двічі поспіль не вклалась: на неї прогін не чекає
        (один невдалий перезапуск, коли не піднявся весь Zigbee, ще нічого не значить)."""
        got = (self._times.get(kind) or {}).get(entity) or []
        if len(got) >= 2 and min(got[-2:]) > self.settle_max:
            return float(got[-1])
        good = sorted(t for t in got if t <= self.settle_max)
        return good[len(good) // 2] if good else None

    def _ask_owners(self) -> bool:
        """Чия кожна сутність. Не вдалось дізнатись — лишається попередній перелік: без нього прогін такий самий, лише без груп."""
        try:
            self._owner = owners(self.ha)
            return True
        except Exception as e:           # noqa: BLE001
            self.log.info("прогони: чиї сутності, не дізнались: %r", e)
            return False

    def _family(self, kind: str) -> dict[str, float]:
        """Звичний час кожної інтеграції — з вивчених часів її сутностей."""
        times: dict[str, list] = {}
        for e in list(self._times.get(kind) or {}):
            key = key_of(self._owner.get(e))
            t = self._typical(kind, e) if key else None
            if t is not None:
                times.setdefault(key, []).append(t)
        size = Counter(map(key_of, self._owner.values()))
        return {k: usual(v, self.settle_max, size[k]) for k, v in times.items()}

    def _groups(self, missing: list, kind: str, entries: dict) -> list[dict]:
        if not self._owner:
            self._ask_owners()
        return group(missing, self._owner, entries, self._family(kind).get, self.settle_max)

    def _allow(self, kind: str, missing, floor: float) -> tuple[float, bool]:
        """(скільки чекати на ці сутності від моменту, коли HA відповів; чи хоч про одну щось відомо).
        Відомій даємо її звичний час із запасом у півтора раза; невідомій — час її інтеграції, але не менше за floor; коли
        й про ту нічого не відомо чи вона зазвичай не встигає — floor. Більше за settle_max не чекаємо."""
        typ = [self._typical(kind, e) for e in missing]
        if None in typ:
            fam = self._family(kind)
            kin = [fam.get(key_of(self._owner.get(e))) for e in missing]
            typ = [t if t is not None else None if k is None or k > self.settle_max else max(k, (floor - 30) / 1.5) for t, k in zip(typ, kin)]
        # Та, що минулими разами не поверталась у відведений час, прогін більше не тримає: піде у звіт, і за нею стежитимуть.
        waits = [floor if t is None else t * 1.5 + 30 for t in typ if t is None or t <= self.settle_max]
        return min(max(waits, default=0), max(self.settle_max, floor)), any(t is not None for t in typ)

    def _learn(self, kind: str, back: dict, missed=(), late: bool = False) -> None:
        """Запам'ятати, за скільки секунд сутності повернулись. missed — ті, що за відведений час не повернулись:
        їм пишемо «довше за межу» (settle_max + 1), інакше пам'ять знала б лише вдалі рази й наступні прогони чекали б
        даремно. late=True — повернулась уже після звіту (стеження): справжній час замінює щойно записаний пропуск,
        а довший за межу нічого не міняє."""
        if kind == "outage":             # після збою живлення часи нічого не кажуть про звичайний перезапуск
            return
        over = self.settle_max + 1
        fresh = {e: round(float(s)) for e, s in back.items() if 0 < s <= self.settle_max}
        fresh.update({e: over for e in missed if e not in fresh})
        if not fresh:
            return
        with self._lock:
            book = self._times.setdefault(kind, {})
            for e, s in fresh.items():
                had = book.pop(e, None) or []          # pop: щойно оновлена стає «найсвіжішою» — витісняються давно не бачені
                if late and had and had[-1] >= over:
                    had = had[:-1]
                book[e] = had[-(KEEP_TIMES - 1):] + [s]
            while len(book) > MAX_LEARNED:
                book.pop(next(iter(book)))
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                tmp = self.dir / "recovery.tmp"
                tmp.write_text(json.dumps(self._times, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.dir / "recovery.json")
            except OSError as e:
                self.log.warning("прогони: часи повернення сутностей не записались: %r", e)

    def _recheck(self) -> None:
        try:
            self.facade.run_engine_now("watchdog")
        except Exception:                # noqa: BLE001 — немає вартового чи фасад тестовий: огляд оновиться за розкладом
            pass

    def settling(self) -> dict | None:
        """«Тихе вікно» для огляду: прогін саме перезапускає чи оновлює щось у Home Assistant, і те, що через це
        зараз не відповідає, — не проблема, а перезапуск. Від надсилання команди до кінця стабілізації, але не довше
        за вікно тиші цього виду прогону: якщо HA так і не повернувся, огляд має сказати про це прямо."""
        with self._lock:
            run = next((r for r in reversed(self.runs) if r["state"] == "running"), None)
            if run is None or run.get("kind") == "pc":
                return None
            steps = {s["id"]: s for s in run["steps"]}
            act, settle = steps.get("act") or {}, steps.get("settle") or {}
            kind = (run.get("plan") or {}).get("kind") or run.get("kind")
            # Лише після того, як команду надіслано (оновлення з копією перед тим довго йде при здоровому HA), і лише
            # для прогонів із власним вікном тиші: перезавантаження однієї інтеграції огляд не приглушує.
            if act.get("state") != "done" or settle.get("state") not in ("pending", "running") or not QUIET.get(kind):
                return None
            since = run.get("sent_at") or act.get("at") or run["started"]
            quiet_at = (steps.get("quiet") or {}).get("at") if (steps.get("quiet") or {}).get("state") == "done" else None
            external = bool(run.get("external"))
            title, target, note = run.get("title"), run.get("target"), settle.get("note") if settle.get("state") == "running" else ""
        # Не довше за вікно тиші вартового (воно почалось на кроці «тиша»): огляд і сповіщення мають казати те саме.
        if self._now() > (quiet_at if quiet_at is not None else since) + QUIET[kind] * 60:
            return None
        whole = kind in ("core", "os", "host")
        return {"kind": kind, "since": since, "external": external, "run": f"{title} — {target}",
                "title": "Home Assistant перезапускається" if whole else "Триває обслуговування Home Assistant",
                "detail": note or "Пов'язані з цим проблеми покажу, коли все запуститься."}

    def _wait(self, plan: dict, before: dict, resumed: dict | None = None) -> str:
        kind, t0 = plan["kind"], self._now()
        if plan["op"] == "update":
            def done():
                if not self._alive():
                    return None
                st = self.ha.get("/api/states/" + plan["entity"], 15)
                a = st.get("attributes") or {}
                if a.get("in_progress"):
                    return None
                if a.get("installed_version") == plan["to"]:
                    return True
                if self._now() - t0 > 180:      # HA живий, нічого не встановлюється, версія стара
                    raise _Stop(f"Оновлення не встановилось: версія лишилась {a.get('installed_version')}.")
                return None
            self._until_stop(done, WAIT[kind], "нова версія")
            return f"Встановлено {plan['to']}" if resumed else f"Встановлено {plan['to']} за {int(self._now() - t0)} с"
        if kind in ("core", "host"):
            went = [False]
            if resumed and self._alive() and self._restarted_since(resumed["since"]):
                return "Home Assistant перезапустився, поки ядро не працювало"
            def back():
                up = self._alive()
                if not up:
                    went[0] = True
                    return None
                if went[0]:
                    return True
                if self._now() - t0 > 180:
                    raise _Stop("Home Assistant так і не пішов на перезапуск.")
                return None
            self._until_stop(back, WAIT[kind], "Home Assistant після перезапуску")
            return "Home Assistant знову працює" if resumed else f"Home Assistant знову працює, {int(self._now() - t0)} с"
        if kind == "addon":
            self._until(lambda: (self.ha.sup(f"/addons/{plan['slug']}/info").get("state") == "started"), WAIT[kind], "додаток запущено")
            return "Додаток запущено" + (UNSURE if resumed and resumed["uncertain"] else "")
        self._until(lambda: next((e["state"] for e in self.ha.get("/api/config/config_entries/entry", 30)
                                  if e["entry_id"] == plan["entry"]), "") == "loaded", WAIT[kind], "інтеграцію завантажено")
        return "Інтеграцію завантажено" + (UNSURE if resumed and resumed["uncertain"] else "")

    def _until_stop(self, cond, timeout: float, what: str) -> None:
        end = self._now() + timeout
        while True:
            try:
                if cond():
                    return
            except _Stop as e:
                raise OpsError(str(e)) from None
            except Exception:            # noqa: BLE001
                pass
            if self._now() >= end:
                raise OpsError(f"Не дочекався: {what} (понад {int(timeout // 60)} хв).")
            self._sleep(self.poll)

    def _settle(self, run: dict, kind: str, before: dict) -> str:
        """Після перезапуску сутності оживають поступово (Zigbee — хвилин п'ять, інвертор — довше). Чекаємо, доки
        повернеться все, що працювало до прогону. Скільки чекати, кажуть минулі прогони (AH-290): сутності, яка
        зазвичай повертається за N секунд, даємо півтора N; тій, про яку нічого не відомо, — settle_floor.
        Що не встигло — піде у звіт, і за ним стежитиме _follow."""
        was = set(before["unavailable"])
        floor = 60 if kind in ("entry", "addon") else self.settle_floor
        with self._lock:                 # від цього моменту рахуємо, за скільки що повернулось; після перезапуску ядра
            t0 = run.setdefault("back_at", self._now())      # посеред кроку відлік той самий, а не з нуля
        late: set = set()                # чого бракувало хоч на одному опитуванні
        back: dict = {}
        want, n, missing = floor, None, None
        ask_left = 3                     # щойно піднятий HA може й не відповісти: чиї сутності, питаємо до трьох разів, доки не скаже
        while True:
            try:
                down = {s["entity_id"] for s in self.ha.get("/api/states", 60) if s["state"] in ("unavailable", "unknown")}
            except Exception:            # noqa: BLE001
                down = None
            gone = self._now() - t0
            if down is not None:
                n, missing = len(down), down - was
                for e in late - missing:
                    back.setdefault(e, gone)
                late |= missing
                if not missing:
                    self._learn(kind, back)
                    return f"Недоступних сутностей: {n} (було {len(was)})"
                if ask_left:             # вдалось — більше не питаємо; і лише коли є кого чекати
                    ask_left = 0 if self._ask_owners() else ask_left - 1
                want, known = self._allow(kind, missing, floor)
            if gone >= want:
                # що блимнуло й знову зникло — не «повернулось»; а що не встигло, пам'ятаємо як пропуск
                self._learn(kind, {e: s for e, s in back.items() if not missing or e not in missing}, missed=missing or ())
                if missing is None:
                    return f"Недоступних сутностей: ? (було {len(was)}) — далі не чекаю"
                return f"Недоступних сутностей: {n} (було {len(was)}): {len(missing)} не повернулись за {_mins(gone)} хв — стежу далі"
            if missing:
                self._step(run, "settle", "running", f"Чекаю на сутності, що ще не повернулись: {len(missing)}"
                           + (f" (зазвичай їм треба до {_mins(want)} хв)" if known else ""))
            self._sleep(self.settle_gap)
