"""Перевірка цілості сховища restic (`restic check`): стан на диску, запуск у ядрі й окремим процесом за розкладом.

Винесено з backups.py (AH-270). Стан пише то ядро, то завдання за розкладом, тож у ньому прикмети того, хто перевіряє:
зник процес — підсумок невідомий, а не «ще триває».
"""
from __future__ import annotations
import json
import os
import pathlib
import subprocess
import threading
import time

from . import os_child, paths

CHECK_FILE = paths.STATE / "restic_check.json"     # останній `restic check`: пише і ядро, і завдання за розкладом
CHECK_TIMEOUT = 2 * 3600
CHECK_ACTION = "backups.restic_check"
CHECK_LOST = "Перевірку перервано: підсумку немає."


class BackupError(Exception):
    """Відмова з текстом для людини."""


class RepoCheck:
    def _register_check(self) -> None:
        actions = getattr(self.facade, "actions", None)
        if actions is not None and any("restic" in t for t in self.targets):
            from .actions import Action, ActionError

            def check(params):
                try:
                    self.start_check("ui", (params or {}).get("target"))
                except BackupError as e:
                    raise ActionError(str(e)) from None
                return "Перевірку сховища запущено: підсумок з'явиться в картці копії."
            actions.register(Action(CHECK_ACTION, "Перевірити сховище restic", "confirm",
                                    "restic перечитає структуру сховища й перевірить, що знімки цілі. Нічого не змінює; "
                                    "триває кілька хвилин, копіювання в цей час не почнеться.",
                                    check, target="Restic на NAS", params={"target": "string?"}))

    def _gone(self, st: dict) -> bool:
        """Чи скінчився процес, що вів цю перевірку. Не видно (запущена з вищими правами) — чекаємо не довше за її межу."""
        alive = os_child.here(st["owner"]) if st.get("owner") else None
        return not alive if alive is not None else self._now() - st.get("started", 0) > CHECK_TIMEOUT + 300

    def _lost_check(self, tid: str | None) -> None:
        if self._kept(tid):                        # про цю вже сказано, лише на диск не лягло
            return
        idle, st = not self._checking, self._check_read(tid)
        if st and st.get("state") == "running" and st.get("owner") and idle and not self._checking and self._gone(st):
            self._write_check(dict(st, state="unknown", ok=None, result=CHECK_LOST, finished=self._now()), tid)
            self._tell(CHECK_ACTION, f"Перевірка сховища restic: {CHECK_LOST}")

    def _check_path(self, tid: str | None = None) -> pathlib.Path:
        """Перше сховище restic — у давньому файлі, решта — кожне у своєму."""
        ids = [t["id"] for t in self.targets if "restic" in t]
        return self._check_file if tid is None or tid not in ids[1:] else self._check_file.with_name(f"restic_check-{tid}.json")

    def _check_read(self, tid: str | None = None) -> dict | None:
        try:
            st = json.loads(self._check_path(tid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return st if isinstance(st, dict) else None

    def _kept(self, tid: str | None) -> dict | None:
        """Підсумок, який не ліг на диск, — доки там не з'явилась новіша перевірка (її міг почати інший процес)."""
        key = str(self._check_path(tid))
        st = self._unsaved.get(key)
        if st and ((self._check_read(tid) or {}).get("started") or 0) > (st[0].get("started") or 0):
            self._unsaved.pop(key, None)
            return None
        return st and st[0]

    def check_state(self, tid: str | None = None) -> dict | None:
        idle = not self._checking                  # до читання: перевірка могла скінчитись, доки ми читали
        if idle and (kept := self._kept(tid)):
            return {k: v for k, v in kept.items() if k != "owner"}
        st = self._check_read(tid)
        if st and st.get("state") == "running" and idle and not self._checking and (self._gone(st) or st.get("owner") == os_child.mark()):
            st.update(state="unknown", ok=None, result=CHECK_LOST)      # процес зник, не дописавши
        if st:
            st.pop("owner", None)
        return st

    def _write_check(self, st: dict, tid: str | None = None, tries: int = 8) -> None:
        path = self._check_path(tid)
        for attempt in range(tries):         # Windows не дає замінити файл, поки його саме читають: повторити
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
                self._unsaved.pop(str(path), None)
                return
            except OSError as e:
                if attempt == tries - 1:
                    self.log.warning("перевірка сховища: стан не записався: %r", e)
                    if st["state"] != "running":
                        self._unsaved[str(path)] = (st, tid)      # підсумок пам'ятаємо й допишемо, коли файл звільниться
                    return
                time.sleep(0.05)

    def start_check(self, by: str = "ui", tid: str | None = None) -> dict:
        cfg = self._cfg(tid)
        with self._lock:
            self._lost_check(tid)
            st = self.check_state(tid)
            if self._checking or (st and st.get("state") == "running"):
                raise BackupError("Перевірка сховища вже виконується.")
            if self.restore and self.restore["state"] == "running":
                raise BackupError("Іде відновлення. Перевірте сховище після нього.")
            self._checking = True
            st = {"state": "running", "started": self._now(), "finished": None, "ok": None, "result": "", "by": by, "owner": os_child.mark()}
            self._write_check(st, tid)
        threading.Thread(target=self._do_check, args=(cfg, st, tid), daemon=True, name="restic-check").start()
        return st

    def run_check(self, by: str, tid: str | None = None) -> dict:
        """Те саме, але в цьому потоці — для завдання за розкладом (окремий процес)."""
        cfg = self._cfg(tid)
        self._lost_check(tid)
        st = self.check_state(tid)
        if st and st.get("state") == "running":
            raise BackupError("Перевірка сховища вже виконується.")
        self._checking = True
        st = {"state": "running", "started": self._now(), "finished": None, "ok": None, "result": "", "by": by, "owner": os_child.mark()}
        self._write_check(st, tid)
        return self._do_check(cfg, st, tid)

    def _do_check(self, cfg: dict, st: dict, tid: str | None = None) -> dict:
        try:
            code, out, err = self._run(cfg, ["check"], CHECK_TIMEOUT)
            low = ((err or "") + (out or "")).lower()
            if code == 0:
                ok, text = True, "Помилок не знайдено."
            elif "already locked" in low or "unable to create lock" in low:
                ok, text = False, "Сховище зараз зайняте іншим процесом restic (напевно, йде копіювання). Спробуйте пізніше."
            else:
                ok, text = False, "restic знайшов помилки: " + ((err or out or "").strip().splitlines() or [f"код {code}"])[-1][:300]
        except subprocess.TimeoutExpired:
            ok, text = False, "Перевірка тривала понад 2 години й була зупинена."
        except BackupError as e:
            ok, text = False, str(e)
        except Exception as e:           # noqa: BLE001 — підсумок має дійти до людини
            ok, text = False, f"Не вдалося перевірити: {e}"
        st = dict({k: v for k, v in st.items() if k != "owner"}, state="done" if ok else "failed", ok=ok, result=text, finished=self._now())
        # Стан «завершено» пишеться останнім: хто побачив його, той уже бачить і запис у журналі, і може почати нову перевірку.
        journal = getattr(self.facade, "journal", None)
        if journal is not None:
            journal.add("ядро" if st["by"] == "ui" else st["by"], CHECK_ACTION, ok, f"Перевірка сховища restic: {text}")
        with self._lock:                 # побачив «завершено» раніше — start_check() зачекає тут, доки ми справді скінчимо
            self._write_check(st, tid, 40)
            self._checking = False
        self.log.info("перевірка сховища restic: %s", text)
        return st
