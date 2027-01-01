"""Процес CLI розмови: запуск, надсилання рядків, зупинка й переривання ходу, межі бюджету й лімітів."""
from __future__ import annotations
import json
import math
import os
import secrets
import threading
from functools import partial

from . import agent_roles, own_roles, difftext, safe_json
from .agent_place import files as place_files
from .agents import DEFAULT_CWD
from .chat_base import ChatError, LIMIT_FRESH, ROLE_MODES, _ARG_DROP


class ChatProcess:
    """Частина Chat: процес CLI."""

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def argv(self) -> list[str]:
        exe = self.reg.exe()
        if not exe:
            raise ChatError("Claude Code не знайдено на цьому комп'ютері.")
        m, role = self.meta, agent_roles.role_of(self.meta)
        argv = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--replay-user-messages", "--mcp-config", str(self.reg.perm_config(self)),
                "--permission-prompt-tool", "mcp__mozok_ask__ask",
                # запобіжник: ключі Mozok агентові недоступні; у дорученні — ще й правки лише у своїй теці
                # і копія файла перед кожною правкою — щоб власник міг скасувати правки ходу (AH-225)
                "--settings", self.reg.guard_settings((m.get("cwd") or DEFAULT_CWD) if self.errand_run or m.get("errand") else None, m["id"], **({"role": agent_roles.wire(role)} if role else {}))]
        # назва — аргумент командного рядка: без знаків, що мають силу в оболонці (CLI може виявитись .cmd)
        argv += ["--resume", m["id"]] if m.get("started") else ["--session-id", m["id"], "--name", m["title"].translate(_ARG_DROP).strip() or "Mozok"]
        for flag, key in (("--model", "model"), ("--effort", "effort"), ("--permission-mode", "mode")):
            val = m.get(key)
            if key == "mode" and (not val or role and val not in ROLE_MODES):
                val = "manual"            # без прапорця діяв би режим із налаштувань користувача
            if val:
                argv += [flag, val]
        if self.reg.kit is not None:
            argv += self.reg.kit.claude_args()       # сервер MCP уже у файлі містка
        if role:
            r = agent_roles.get(role)
            # слова власної ролі пише людина: будь-якою мовою й у кілька рядків, тож вони їдуть файлом, а не аргументом
            argv += ["--append-system-prompt-file", str(self.reg.private_file(f"{m['id']}.role.txt", r["prompt"]))] if "own" in r else ["--append-system-prompt", r["prompt"]]
            argv += agent_roles.tools_arg(role)
        if self.errand_run or m.get("errand") or role:
            # Доручення працює без власника: лише сервери з нашого файла (місток дозволів і Mozok, що знає цю розмову).
            # Розмова з роллю — так само: чужих серверів роль не знає, а Mozok має бачити, чия це розмова.
            # Інакше той самий Mozok, зареєстрований у Claude Code окремо, обійшов би перелік дозволів для доручень.
            argv += ["--strict-mcp-config"]
            if "--allowedTools=mcp__mozok" not in argv:
                argv += ["--allowedTools=mcp__mozok"]
        return argv

    def start(self):
        if self.alive():
            return
        self._known_role()                   # разом зі звіркою: режим і дозволи з файла — лише підтверджені (AH-326)
        state = lambda: (self.meta.get("mode"), self.meta.get("role"), own_roles.version(self.meta.get("role")))      # noqa: E731
        began = state()
        self.key = secrets.token_urlsafe(24)
        # Процес, запущений як доручення, лишається ним до свого кінця: власник, що написав у розмову посеред ходу,
        # знімає позначку з розмови, але вже запущений хід не має від цього отримати ширші права.
        self.errand_run = bool(self.meta.get("errand"))
        self.reg.look()
        try:
            argv = self.argv()
        except OSError as e:
            raise ChatError(f"Файл налаштувань розмови не записався, тож вона не запускається. Спробуйте за мить. ({e})") from e
        cwd = self.meta.get("cwd") or DEFAULT_CWD
        if not self.reg.is_folder(cwd):
            raise ChatError(f"Теки {cwd} немає.")
        try:
            self.proc = self.reg.spawn(argv, cwd)
        except OSError as e:
            raise ChatError(f"Не вдалося запустити {self.CLI}: {e}") from e
        if self.meta.get("unsure") or began != state():      # печатка їх відкинула або людина змінила роль, поки процес запускався
            self.stop()
            raise ChatError("Дозволи розмови щойно змінились. Надішліть повідомлення ще раз.")
        self.last_io = self.reg.now()
        self.replays = False
        with self.lock:
            self.halting = None           # прохання перервати стосувалось попереднього процесу
        proc = self.proc
        threading.Thread(target=self._read, args=(proc,), daemon=True, name=f"chat-{self.meta['id'][:8]}").start()
        threading.Thread(target=self._errors, args=(proc,), daemon=True).start()

    def _write(self, proc, line: dict):
        """Один рядок JSON у stdin процесу; з будь-якого потоку."""
        with self.stdin_lock:
            proc.stdin.write(json.dumps(line, ensure_ascii=False) + "\n")
            proc.stdin.flush()

    def _ask_halt(self, proc):
        """Попросити CLI перервати хід. Не чекає на відповідь: кінець ходу прийде своєю подією."""
        self._write(proc, {"type": "control_request", "request_id": "halt-" + secrets.token_hex(4), "request": {"subtype": "interrupt"}})

    def _goes_on(self, queued: bool) -> bool:
        """Чи триває хід, хоч повідомлення й не передано."""
        return queued

    def _deliver(self, seq: int, said: str, blocks: list[dict], shown: list[dict]):
        """Передати повідомлення процесові. blocks — невеликі зображення для Claude, shown — опис усіх вкладень."""
        content = ([{"type": "text", "text": said}] if said else []) + blocks if blocks else said
        self._write(self.proc, {"type": "user", "message": {"role": "user", "content": content}})

    def _limits(self) -> dict:
        """Ліміти тієї підписки, під якою працює ця розмова."""
        return self.reg._limits() or {}

    def stop(self, why: str = ""):
        with self.lock:
            proc, self.proc = self.proc, None
            self.halting = None
            self.key, self.errand_run = "", False     # ключ і статус доручення живуть рівно стільки, скільки процес
            was_busy, self.busy, self.partial, self.phase = self.busy, False, "", {}
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        with self.lock:
            over, self.over, self.steps = self.over, None, 0
            waiting = [p for p in self.pending.values() if not p["done"]]
        for p in waiting:
            self._settle(p, False, "Хід перервано.", "mozok")
        if was_busy and over:             # зупинка за бюджетом — підсумок ходу: власник має про неї дізнатись
            self.emit("result", ok=True, stopped=True, budget=over)
        elif was_busy and why:
            self.emit("note", text=why)
        self._drop()
        self.touch()

    def interrupt(self, why: str = "", grace: float = 6.0, turn: int | None = None):
        """Перервати хід, не вбиваючи CLI: він зупиняє поточний крок і лишається готовим до наступного повідомлення.
        Не послухався за кілька секунд, не приймає команду або просять удруге — зупиняємо процес, як раніше."""
        proc = self.proc
        with self.lock:
            if turn is not None and (turn != self.turn or not self.busy):
                return None               # бюджет вирішив зупинити хід, якого вже немає: наступний не чіпаємо
            again = self.halting is proc
            waiting = [p for p in self.pending.values() if not p["done"]]
        if proc is None or proc.poll() is not None or not self.busy or again:
            return self.stop(why)
        for p in waiting:                 # дозвіл, на який чекав перерваний крок, уже нікому не потрібен
            self._settle(p, False, "Хід перервано.", "mozok")
        try:
            self._ask_halt(proc)
        except (OSError, AttributeError, ValueError):
            return self.stop(why)
        with self.lock:
            self.halting = proc
            self.phase = {"what": "stopping", "since": round(self.reg.now(), 1)}
            self.rev += 1
            self.lock.notify_all()

        def watchdog():
            if self.halting is proc and self.proc is proc:
                self.stop(why)
        t = threading.Timer(grace, watchdog)
        t.daemon = True
        t.start()

    def _limit_seen(self) -> tuple[float | None, bool]:
        """Скільки п'ятигодинного ліміту підписки використано, %, і чи ці дані свіжі.
        Джерела: рядок стану сесій у терміналі та повідомлення про ліміт від CLI самої розмови; береться більше.
        У межах одного вікна використання лише росте, тож і давнє число — чесна нижня межа, доки вікно не скинулось.
        Без часу скидання числу не вірять зовсім. Несвіжі дані — межа може спрацювати запізно, вікно про це каже."""
        now, seen, fresh = self.reg.now(), [], False
        lim = self._limits()
        row = next((i for i in lim.get("items") or [] if isinstance(i, dict) and i.get("id") == "five_hour"), None)
        upd = lim.get("updated")
        if (row and isinstance(row.get("used"), (int, float)) and isinstance(row.get("resets_at"), (int, float)) and row["resets_at"] > now):
            seen.append(float(row["used"]))
            fresh = isinstance(upd, (int, float)) and 0 <= now - upd <= LIMIT_FRESH
        with self.lock:
            own, at = self.info.get("rate_limit") or {}, self.info.get("rate_limit_at") or 0
        u = own.get("utilization")
        if (own.get("rateLimitType") == "five_hour" and isinstance(u, (int, float)) and not isinstance(u, bool) and math.isfinite(u)
                and isinstance(own.get("resetsAt"), (int, float)) and own["resetsAt"] > now):
            seen.append(float(u) * 100 if u <= 1 else float(u))      # CLI називає частку, рядок стану — відсотки
            fresh = fresh or 0 <= now - at <= LIMIT_FRESH
        return (max(seen) if seen else None), fresh

    def _limit_used(self) -> float | None:
        return self._limit_seen()[0]

    def check_budget(self) -> dict | None:
        """Бюджет ходу (AH-239): перевищено час, кількість кроків чи частку ліміту підписки — хід м'яко зупиняється.
        Викликається на кожен виклик інструмента й фоновим потоком. Повертає перевищену межу, якщо зупинив.
        Час, поки агент чекає на відповідь власника (дозвіл, питання), у бюджет не йде."""
        with self.lock:
            b = self.meta.get("budget")
            if not self.busy or self.over or self.halting is not None or not isinstance(b, dict) or not b:
                return None
            turn, over = self.turn, None
            asking = any(not p["done"] for p in self.pending.values())
            if b.get("minutes") and not asking and self.reg.now() - self.turn_since - self.waited >= b["minutes"] * 60:
                over = {"kind": "minutes", "n": b["minutes"]}
            elif b.get("steps") and self.steps > b["steps"]:
                over = {"kind": "steps", "n": b["steps"]}
        if over is None and b.get("limit"):
            used = self._limit_used()            # читає файл — не під замком розмови
            if used is not None and used >= b["limit"]:
                over = {"kind": "limit", "n": b["limit"], "used": round(used)}
        if over is None:
            return None
        with self.lock:
            if not self.busy or self.over or self.halting is not None or self.turn != turn:
                return None
            self.over = over
        self.interrupt("Хід зупинено за бюджетом розмови.", turn=turn)
        return over

    def _drop(self):
        """Повідомлення з черги, яких агент так і не побачив (хід перервано або процес зник): сказати про це чесно."""
        with self.lock:
            lost, self.owed = [seq for seq, queued in self.owed if queued], []
        if lost:
            self.emit("dropped", of=lost)

    def _phase(self, what: str = "", **extra):
        with self.lock:
            if not what:
                self.phase = {}
            elif self.phase.get("what") == what and self.phase.get("name") == extra.get("name"):
                self.phase.update(extra)
            else:
                self.phase = {"what": what, "since": round(self.reg.now(), 1), **extra}
            self.rev += 1
            self.lock.notify_all()

    def _errors(self, proc):
        tail = []
        for line in proc.stderr:
            tail = (tail + [line.strip()])[-5:]
        self._stderr = [x for x in tail if x]

    def _read(self, proc):
        for line in proc.stdout:
            self.last_io = self.reg.now()
            try:
                msg = safe_json.loads(line)
            except ValueError:
                continue
            try:
                self._take(proc, msg)
            except Exception as e:      # noqa: BLE001 — один незрозумілий рядок не має зупиняти розмову
                self.reg.log.debug("розмова %s: рядок не розібрано: %r", self.meta["id"], e)
        code = proc.wait()
        if self.proc is proc:           # процес завершився сам, а не через stop()
            self.proc = None
            with self.lock:
                was_busy, self.busy, self.partial, self.phase = self.busy, False, "", {}
                over, self.over, self.steps, self.halting = self.over, None, 0, None
                waiting = [p for p in self.pending.values() if not p["done"]]
            for p in waiting:                   # відповідати вже нікому: картка не має лишатись у «Вхідних»
                self._settle(p, False, "Хід перервано.", "mozok")
            self._drop()
            if was_busy and over:           # CLI вийшов у відповідь на зупинку за бюджетом: це підсумок, а не аварія
                self.emit("result", ok=True, stopped=True, budget=over)
            elif was_busy:
                err = " ".join(getattr(self, "_stderr", []))[-300:]
                self.emit("error", text=f"{self.CLI} завершився посеред ходу (код {code})." + (f" {err}" if err else ""))
            self.touch()

    def _take(self, proc, msg):
        """Одне повідомлення від процесу proc."""
        self.handle(msg)

    def _diff(self, tool: str, data) -> dict:
        """Правка файла — ще й дифом «було / стало» (AH-224); помилка показу не має зупиняти розмову."""
        try:
            d = difftext.for_tool(tool or "", data, self.meta.get("cwd") or DEFAULT_CWD,
                                  difftext.spots if self.reg.place is None else partial(place_files.spots, self.reg.place))
        except Exception as e:      # noqa: BLE001
            self.reg.log.debug("розмова %s: диф не побудовано: %r", self.meta["id"], e)
            return {}
        return {"diff": d} if d else {}
