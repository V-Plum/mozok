"""Життєвий цикл ядра під оболонкою Mozok (AH-177): що зараз працює, пауза всього, завершення.

  activity() — що обірве вихід: хід розмови, термінал агента, що працює, завдання, прогін оновлення,
               бекап. Для вікна «Вийти, коли закінчать».
  set_hold() — пауза на N хвилин: завдання за розкладом не стартують (потім надолужуються по одному),
               сповіщення вимкнені наявним Mute («Home Assistant не відповідає» проходить, як завжди).
               Вартовий перевіряє далі. Пауза переживає перезапуск ядра (state/hold.json).
  shutdown() — коректне завершення за ≤5 с: стан у MQTT («stopped» — вийшли свідомо, «restarting» —
               оболонка перезапускає ядро), розмови й служби зупинено, стан записано.
"""
from __future__ import annotations
import json
import os
import pathlib
import threading
import time

from . import paths, startup

_HOLD = paths.STATE / "hold.json"
MAX_HOLD_MIN = 24 * 60
EXIT_BUDGET = 4.5               # с до примусового завершення процесу


class Lifecycle:
    def __init__(self, facade, log, hold_file: pathlib.Path = _HOLD, now=time.time, exit_fn=os._exit):
        self.facade, self.log, self._file, self._now, self._exit = facade, log, hold_file, now, exit_fn
        self._lock = threading.Lock()
        self.publish_state = None          # (значення) → MQTT; ставить ядро
        self.stop_core = None              # () → зупинити головний цикл; ставить ядро
        self.closing: str | None = None    # "stopped" | "restarting" — завершення вже почато
        try:
            saved = json.loads(hold_file.read_text(encoding="utf-8"))
            self._until, self._muted = saved.get("until"), bool(saved.get("muted"))
        except Exception:      # noqa: BLE001 — файла немає: паузи немає
            self._until, self._muted = None, False

    # ---- пауза ----
    def hold_until(self) -> float | None:
        with self._lock:
            if self._until is not None and self._now() >= self._until:
                self._until, self._muted = None, False
                self._write()
            return self._until

    def held(self) -> bool:
        return self.hold_until() is not None

    def _write(self) -> None:
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            self._file.write_text(json.dumps({"until": self._until, "muted": self._muted}), encoding="utf-8")
        except OSError as e:
            self.log.warning("пауза: стан не записано: %r", e)

    def set_hold(self, minutes: float) -> None:
        """minutes > 0 — пауза на стільки хвилин; 0 — зняти."""
        minutes = max(0.0, min(float(minutes), MAX_HOLD_MIN))
        mute = self.facade.mute_until()
        with self._lock:
            if minutes:
                self._until = self._now() + minutes * 60
                # Mute ставимо свій лише тоді, коли він не довший за паузу: чужий довший не скорочуємо.
                ours = mute is None or (mute != 0 and mute <= self._until) or self._muted
                self._muted = bool(ours)
            else:
                ours, self._until, self._muted = self._muted, None, False
            self._write()
        if minutes and ours:
            self.facade.set_mute(minutes)
        elif not minutes and ours and mute is not None:
            self.facade.set_mute(None)
        self.log.info("пауза всього: %s", f"на {minutes:g} хв" if minutes else "знято")

    # ---- що зараз працює ----
    def activity(self) -> dict:
        busy: list[dict] = []
        f = self.facade

        def collect(what, fn):
            try:
                fn()
            except Exception as e:      # noqa: BLE001 — одне джерело не має ламати перелік
                self.log.debug("activity: %s недоступне: %r", what, e)

        def chats():
            for c in f.chats.describe()["chats"]:
                if c.get("busy"):
                    busy.append({"kind": "chat", "title": c.get("title") or "Розмова"})

        def terminals():
            for s in f.agents.describe()["sessions"]:
                if s.get("alive") and (s.get("status") or {}).get("working"):
                    busy.append({"kind": "terminal", "title": s.get("title") or s.get("id") or "Термінал"})

        def jobs():
            backups = {t["job"] for t in getattr(getattr(f, "backups", None), "targets", [])}
            for j in f.jobs.list():
                if j.get("kind") == "service":      # постійна служба працює завжди — це не «робота, що триває»
                    continue
                if j.get("running"):
                    busy.append({"kind": "backup" if j["id"] in backups else "job", "title": j["title"]})

        def runs():
            for r in f.ops.runs:
                if r.get("state") == "running":
                    busy.append({"kind": "run", "title": f'{r.get("title") or "Прогін"} — {r.get("target") or ""}'.rstrip(" —")})

        def backup_extra():
            b = f.backups
            if (b.restore or {}).get("state") == "running":
                busy.append({"kind": "backup", "title": "Відновлення з копії"})
            if (b.check_state() or {}).get("state") == "running":
                busy.append({"kind": "backup", "title": "Перевірка сховища restic"})

        def acts():
            busy.extend({"kind": "action", "title": x} for x in f.actions.running())

        def approved():                 # власник дозволив, агентова дія виконується (дії з реєстру вже названо вище)
            busy.extend({"kind": "action", "title": f"{r['title']} — {r['target']}"} for r in f.gateway.approvals.executing() if r["tool"] != "action_run")

        for what, fn, attr in (("розмови", chats, "chats"), ("термінали", terminals, "agents"), ("завдання", jobs, "jobs"),
                               ("прогони", runs, "ops"), ("бекапи", backup_extra, "backups"),
                               ("дії", acts, "actions"), ("схвалені запити", approved, "gateway")):
            if getattr(f, attr, None) is not None:
                collect(what, fn)
        return {"busy": busy, "hold_until": self.hold_until()}

    # ---- завершення ----
    def exit_code(self) -> int:
        """Чистий вихід systemd вважає кінцем роботи й ядра не піднімає, тож перезапуск має власний код. Під оболонкою — 0."""
        return startup.EXIT_RESTART if self.closing == "restarting" and os.name != "nt" and os.environ.get("INVOCATION_ID") else 0

    def shutdown(self, deliberate: bool) -> None:
        """Почати завершення й одразу повернутись; процес зникне за ≤5 с."""
        with self._lock:
            if self.closing:
                return
            self.closing = "stopped" if deliberate else "restarting"
        self.log.info("=== завершення ядра: %s ===", "свідомий вихід" if deliberate else "перезапуск оболонкою")
        threading.Thread(target=self._close, daemon=True, name="shutdown").start()
        # Запобіжник: що б не зависло — процес зникне вчасно.
        t = threading.Timer(EXIT_BUDGET, self._exit, args=(self.exit_code(),))
        t.daemon = True
        t.start()

    def _close(self) -> None:
        time.sleep(0.3)                 # дати відповіді HTTP піти до оболонки
        f = self.facade
        steps = (("лічильник стартів", lambda: f.adapt.steady() if getattr(f, "adapt", None) else None),      # AH-197: зупинка за командою — не збій
                 ("MQTT", lambda: self.publish_state and self.publish_state(self.closing)),
                 ("розмови", lambda: f.chats.shutdown() if getattr(f, "chats", None) else None),
                 ("служби", lambda: f.services.stop_all() if getattr(f, "services", None) else None),
                 ("завдання", lambda: f.jobs.flush() if getattr(f, "jobs", None) else None),
                 ("цикл", lambda: self.stop_core and self.stop_core()))
        for what, fn in steps:
            try:
                fn()
            except Exception as e:      # noqa: BLE001 — один крок не має зупиняти решту
                self.log.warning("завершення: %s — %r", what, e)
