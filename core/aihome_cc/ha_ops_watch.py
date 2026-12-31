"""Перезапуски Home Assistant, зроблені не з Mozok (AH-291), і стеження за звітом «із погіршеннями» (AH-290)."""
from __future__ import annotations
import datetime
import json
import secrets

from . import ha_groups
from .ha_compare import shrink, snapshot
from .ha_ops_base import EXTERNAL_BROKE, EXTERNAL_LOST, EXTERNAL_TITLE, OUTAGE_SEC, OUTAGE_TITLE, OpsError, QUIET, STEP_TITLES, _mins

LOOK_TRIES = 20                  # скільки разів (раз на follow_gap) питати, які інтеграції не піднялись


class Watch:
    """Частина HaOps: спостереження за чужими перезапусками."""

    def _watch_loop(self) -> None:
        while True:
            try:
                self._watch_step()
            except Exception as e:       # noqa: BLE001 — спостереження не має зупинитись через один збій
                self.log.warning("прогони: спостереження за перезапусками HA: %r", e)
            self._sleep(self.watch_gap)

    def _watch_step(self) -> None:
        """Один крок спостереження. HA зник і повернувся, а всі його стани записано заново — його перезапустили
        (з його власного вікна, автооновленням, після збою живлення). Тоді те саме, що й після нашого перезапуску:
        вікно тиші, очікування за вивченим часом, звіт і стеження — прогоном «не з Mozok»."""
        now = self._now()
        gap, self._w_last = now - self._w_last if self._w_last is not None else 0, now
        if gap > max(3 * self.watch_gap, 120):      # комп'ютер спав чи ядро зависало: що було з HA за цей час, ми не бачили —
            self._w_down = self._w_up = self._w_base = None      # давній перезапуск не видаємо за щойний
        with self._lock:
            busy = any(r["state"] == "running" for r in self.runs)
            last_end = max((r.get("finished") or 0 for r in self.runs), default=float("-inf"))
        if busy:                         # наш власний прогін сам усе веде; знімок «як було» потім зробимо заново
            self._w_down = self._w_base = None
            return
        if not self._alive():
            if self._w_down is None:
                self._w_down = now
            return
        if self._w_down is not None:
            down, self._w_down = self._w_down, None
            base, up, self._w_base = self._w_base, self._w_up, None
            # Одразу після нашого прогону HA ще може «доперезапускатись» — це не чужий перезапуск.
            if base is not None and up is not None and down - last_end > 120 and self._restarted_since(up):
                self._external(base, down)
                self._w_last = self._now()      # стеження за прогоном тривало хвилини: це не «комп'ютер спав»
                return
        self._w_up = now
        if self._w_base is None or now - self._w_base_at >= self.baseline_gap:
            try:
                self._w_base, self._w_base_at = snapshot(self.ha), now
            except Exception:            # noqa: BLE001 — не вдалося зараз, спробуємо наступного разу
                pass

    def _external(self, before: dict, down_at: float) -> None:
        now = self._now()
        # Довга перерва — це вже не перезапуск, а збій живлення чи холодний старт: огляд тоді нічого не ховає,
        # сповіщення не приглушуються, а часи повернення не вчаться (вид «outage» не має ні вікна тиші, ні пам'яті).
        cold = now - down_at > OUTAGE_SEC
        plan = {"op": "restart", "kind": "outage" if cold else "core", "title": OUTAGE_TITLE if cold else EXTERNAL_TITLE,
                "target": "Home Assistant Core", "name": "Home Assistant Core", "external": True}
        steps = {"act": ("done", f"Не з Mozok: Home Assistant не відповідав {_mins(now - down_at)} хв"), "wait": ("done", "Home Assistant знову працює"),
                 "settle": ("pending", ""), "compare": ("pending", "")}
        rid = "op_" + secrets.token_hex(4)
        try:                             # знімок «до» — раніше за сам прогін: поновлення після збою має з чим порівняти
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / f"{rid}-before.json").write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            self.log.warning("прогони: знімок «до» для чужого перезапуску не записався: %r", e)
            return
        with self._lock:
            if any(r["state"] == "running" for r in self.runs):
                try:
                    (self.dir / f"{rid}-before.json").unlink()
                except OSError:
                    pass
                return
            run = {"id": rid, "op": "restart", "kind": plan["kind"], "title": plan["title"], "target": plan["target"],
                   "by": "Home Assistant", "started": now, "finished": None, "state": "running", "result": "", "from": None, "to": None,
                   "report": None, "plan": dict(plan), "external": True, "sent_at": now,
                   "steps": [{"id": s, "title": STEP_TITLES[s], "state": st, "note": note, "at": now if st == "done" else None}
                             for s, (st, note) in steps.items()]}
            self.runs.append(run)
            self._save()
        cur = ["settle"]
        try:
            self.facade.journal.add("ядро", "ops.restart", True, f"Помічено: {plan['title']} — стежу, чи все повернеться")
            if not cold:
                try:                     # сповіщення мовчать стільки ж, як після нашого перезапуску (AH-292)
                    self._hush(QUIET["core"])
                except Exception as e:   # noqa: BLE001 — без вікна тиші прогін усе одно корисний
                    self.log.warning("прогін %s: вікно тиші не ввімкнулось: %r", run["id"], e)
            self._after(run, plan, before, "settle", cur)
        except Exception as e:           # noqa: BLE001 — HA знову зник посеред перевірки: цього прогону ніхто не запускав, «збій» тут ні до чого
            self.log.warning("прогін %s: перевірку після чужого перезапуску не завершено: %r", run["id"], e)
            try:
                lost = isinstance(e, (OpsError, OSError)) or not self._alive()     # URLError теж OSError
            except Exception:            # noqa: BLE001
                lost = True
            text = EXTERNAL_LOST if lost else EXTERNAL_BROKE.format(e=str(e) if isinstance(e, OpsError) else repr(e))
            self._step(run, cur[0], "unknown", text)
            self._finish(run, "unknown", text)

    def _follow(self, run: dict) -> None:
        """Звіт «із погіршеннями» не вирок: інтеграція могла просто довго стартувати. Раз на follow_gap звіряємо
        його з Home Assistant; що повернулось — зникає зі звіту (і вчить, скільки цьому треба часу), а коли
        не лишилось нічого — прогін стає «готово». За follow_sec стеження закінчується, і звіт лишається, як є."""
        kind = (run.get("plan") or {}).get("kind") or run.get("kind")
        try:
            while True:
                with self._lock:
                    until, rep, state = run.get("follow_until"), run.get("report"), run["state"]
                if state != "warn" or not rep or not until or self._now() >= until:
                    break
                self._sleep(self.follow_gap)
                with self._lock:
                    busy = any(r["state"] == "running" for r in self.runs)
                if busy:                 # інший прогін саме щось перезапускає: його недоступні — не наші
                    continue
                try:
                    now = snapshot(self.ha, live=True)
                except Exception:        # noqa: BLE001 — HA саме не відповідає: спробуємо за хвилину
                    continue
                if not now.get("running"):      # HA ще запускається (його перезапустили не з Mozok): сутностей може просто ще не бути
                    continue
                left = shrink(rep, now)
                if left["worse"] >= rep["worse"]:
                    continue
                took = self._now() - (run.get("back_at") or run.get("finished") or self._now())
                self._learn(kind, {e: took for e in set(rep["newly_unavailable"]) - set(left["newly_unavailable"])}, late=True)
                with self._lock:
                    run["report"] = left
                    if not left["worse"]:
                        run.update(state="done", recovered_at=self._now(),
                                   result=f"Готово: усе, що після прогону було недоступне, повернулось (останнє — через {_mins(took)} хв).")
                        for s in run["steps"]:      # нотатки кроків писались до того, як усе повернулось
                            if s["id"] == "compare":
                                s["note"] = "Без погіршень: усе повернулось пізніше"
                            elif s["id"] == "settle":
                                s["note"] = s["note"].replace(" — стежу далі", " — повернулись пізніше")
                    self._save()
                if not left["worse"]:
                    self.facade.journal.add("ядро", "ops." + run["op"], True, f"{run['title']} — {run['target']}: {run['result']}")
                    self.log.info("прогін %s: усе недоступне повернулось за %d с", run["id"], took)
                    self._recheck()
            self._look_stuck(run)
        except Exception as e:           # noqa: BLE001 — стеження не має нічого зламати: звіт лишається, як був
            self.log.warning("прогін %s: стеження за звітом зупинилось: %r", run.get("id"), e)
        finally:
            with self._lock:
                if "follow_until" in run:
                    self._gave_up(run)
                    self._save()

    def _look_stuck(self, run: dict) -> None:
        """Стеження здалося: які інтеграції зі звіту так і не завантажились — для них картка пропонує перезавантаження.
        Поки HA не відповідає, запускається чи його саме перезапускає інший прогін, його слово нічого не варте: чекаємо."""
        for n in range(LOOK_TRIES):
            if n:
                self._sleep(self.follow_gap)
            with self._lock:
                rep = run.get("report") if run["state"] == "warn" else None
                busy = any(r["state"] == "running" for r in self.runs)
            if not rep:
                return
            try:
                if busy or not self._alive():
                    continue
                ids = ha_groups.stuck(rep, self.ha.get("/api/config/config_entries/entry", 60))
            except Exception:            # noqa: BLE001
                continue
            with self._lock:
                run["report"] = dict(rep, stuck=ids)
            return

    @staticmethod
    def _gave_up(run: dict) -> None:
        """Стеження за звітом скінчилось: позначка зникає, а нотатка кроку більше не обіцяє «стежу далі»."""
        run.pop("follow_until", None)
        if run["state"] == "warn":
            for s in run["steps"]:
                if s["id"] == "settle":
                    s["note"] = s["note"].replace(" — стежу далі", " — і пізніше теж")

    def _restarted_since(self, t: float) -> bool | None:
        """Чи перезапускався HA після моменту t: після старту всі стани записано заново, тож найстаріший
        `last_updated` не старший за старт. None — зрозуміти не вдалося."""
        try:
            stamps = [s["last_updated"] for s in self.ha.get("/api/states", 60) if s.get("last_updated")]
            if not stamps:
                return None
            oldest = min(datetime.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp() for x in stamps)
        except Exception:                # noqa: BLE001
            return None
        return oldest >= t - 5
