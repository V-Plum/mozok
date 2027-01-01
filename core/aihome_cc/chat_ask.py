"""Запити агента до власника: дозволи, питання, плани й відповіді на них."""
from __future__ import annotations
import time
import uuid

from . import agent_guard, agent_roles, chat_rules
from .agents import DEFAULT_CWD
from .chat_base import (CARD_CAP, ChatError, FILE_TOOLS, MAX_ANSWER, MAX_PLAN, MAX_RULES, MAX_RULE_MINUTES, PLAN_BACK, PLAN_TOOL,
                        QUESTION_TOOL, brief, inside, questions_of, rule_minutes)


class ChatAsk:
    """Частина Chat: дозволи й питання."""

    def is_errand(self) -> bool:
        """Чи діють для розмови обмеження доручення: позначка розмови або процес, який запущено як доручення."""
        return bool(self.meta.get("errand")) or self.errand_run

    def ask(self, tool: str, data, tool_id: str | None) -> dict:
        """Запит дозволу від CLI: показати картку й чекати відповіді власника (викликається з потоку запиту містка)."""
        if self.reg.place is None:
            return self._ask(tool, data, tool_id)
        with self.reg._lock:                                 # кожен запит тримає потік до години: чужому користувачеві — не більше, ніж є місць
            if self.asking >= 12 or self.reg.asking >= 40:
                return {"allow": False, "message": "Забагато запитів дозволу водночас. Дочекайтесь відповіді на попередні."}
            self.asking += 1
            self.reg.asking += 1
        try:
            return self._ask(tool, data, tool_id)
        finally:
            with self.reg._lock:
                self.asking -= 1
                self.reg.asking -= 1

    def ask_from_cli(self, tool: str, data, tool_id) -> dict:
        """Запит, який прийшов від містка чи хука з ключем цієї розмови."""
        return self.ask(tool, data, tool_id)

    def _ask(self, tool: str, data, tool_id: str | None) -> dict:
        role = agent_roles.role_of(self.meta)
        why = None if tool.startswith(agent_guard.OWN_TOOLS) else agent_roles.cli_refusal(role, tool)      # другий рубіж ролі (AH-235); перший — хук
        if why:
            self.emit("note", text=f"Роль «{agent_roles.title(role)}» не має інструмента {tool[:80]}: відмовлено.")
            return {"allow": False, "message": why}
        self.reg.verify_rules()
        plan_role = bool(role) and self.meta.get("provider") == "codex" and self.meta.get("mode") == "plan"      # у «плані» Codex команди лишаються: кожна — за згодою
        once = agent_roles.asks_always(role) or plan_role or chat_rules.only_once(tool, data)    # правила «завжди» й «на час» на таку розмову не діють
        touched = self._touches(tool, data) or [None] if tool in FILE_TOOLS else self._touches(tool, data)      # у Codex одна правка буває на кілька файлів
        for path in touched if self.is_errand() else []:      # доручення править файли лише у своїй теці (AH-244); перший рубіж — хук
            root = self.meta.get("cwd") or DEFAULT_CWD
            if not isinstance(path, str) or not (inside if self.reg.place is None else self.reg.place.inside)(path, root):
                self.emit("note", text=f"Доручення хотіло правити файл поза своєю текою ({str(path)[:300]}): відмовлено.")
                return {"allow": False, "message": f"Доручення править файли лише у своїй теці ({root}). Цю правку не виконано й власника про неї не питали: "
                                                   "якщо вона потрібна, напишіть про це у відповіді."}
            from . import agent_guard as _guard
            why = (_guard.errand_refusal if self.reg.place is None else self.reg.place.refusal)("Edit", {"file_path": path}, root)       # те саме, що в хуку: налаштування агента, редактора й git (AH-276)
            if why:
                self.emit("note", text=f"Доручення хотіло правити файл налаштувань у своїй теці ({str(path)[:300]}): відмовлено.")
                return {"allow": False, "message": why}
        asks = tool == QUESTION_TOOL and bool(questions_of(data))
        # План (AH-223) — рішення власника щоразу: жодне правило «завжди» чи «на годину» його не покриває.
        plans = tool == PLAN_TOOL
        plan = data.get("plan") if plans and isinstance(data, dict) and isinstance(data.get("plan"), str) else ""
        shown = {k: v for k, v in data.items() if k != "plan"} if plans and isinstance(data, dict) else data   # план — окремим полем, не двічі
        with self.lock:                       # план субагента — не план розмови: режим розмови від нього не залежить
            sub = plans and any(e.get("kind") == "tool" and e.get("tool_id") == tool_id and e.get("parent") for e in reversed(self.events))
        hour = chat_rules.hour_of(tool, data)
        rule = chat_rules.rule_of(tool, data)                 # для командного рядка — сама команда, а не весь інструмент (AH-324)
        keep = rule is not None and len(self.meta.get("allow") or []) < MAX_RULES
        if rule and not once and not asks and not plans and rule in (self.meta.get("allow") or []):   # правило власника «завжди дозволяти» для цієї розмови
            self.emit("auto", tool_id=tool_id, name=tool)
            return {"allow": True, "message": ""}
        if hour and not once and not asks and not plans and hour in self._temp():                     # тимчасовий дозвіл ще діє (AH-240)
            self.emit("auto", tool_id=tool_id, name=tool, temp=True)
            return {"allow": True, "message": ""}
        req = uuid.uuid4().hex[:12]
        diff = self._diff(tool, data)
        short = dict(diff["diff"], lines=diff["diff"]["lines"][:80], more=diff["diff"]["more"] + max(0, len(diff["diff"]["lines"]) - 80)) if diff else None
        full, small = brief(shown, CARD_CAP, 1000), brief(shown, 600)
        # Картка поверх вікна вкорочена: чого на ній не видно, на те з неї й не погоджуються — лише в розмові.
        hides = bool(short and short["more"] > diff["diff"]["more"]) or (small != full and not (short and not short["more"] and not short.get("cut")))
        p = {"req": req, "done": False, "allow": False, "message": "", "tool": tool, "t": round(self.reg.now(), 1),
             "input": small, **({"cut": True} if hides else {}), "raw": data if asks else None, "question": asks, "data": data, "shown": diff.get("diff"), **({"diff": short} if short else {}), **({"once": True} if once else {}), "rule": rule if keep else None, "hour": hour,
             **({"plan": True, "sub": bool(sub), "plan_text": plan.strip()[:240] + ("…" if len(plan.strip()) > 240 else "")} if plans else {})}
        with self.lock:
            began, turn = self.reg.now(), self.turn      # відлік очікування — з миті, коли запит став видимим
            self.pending[req] = p
        self.emit("ask", req=req, tool_id=tool_id, name=tool, input=full, **diff, **({"question": True} if asks else {}), **({"once": True} if once else {}),
                  **({"full": True} if rule is not None and not keep else {}),          # перелік сталих дозволів повний
                  **({"exact": keep} if tool in chat_rules.COMMAND_TOOLS or tool == chat_rules.NETWORK else {}),      # що пропонувати назавжди: цю команду чи нічого
                  **({"plan": True, "plan_text": plan[:MAX_PLAN], **({"plan_cut": True} if len(plan) > MAX_PLAN else {})} if plans else {}))
        if self.reg.on_ask is not None:      # Telegram дізнається одразу, а не з наступним обходом (AH-305)
            self.reg.on_ask()
        deadline = time.monotonic() + self.reg.ask_wait
        with self.lock:
            while not p["done"] and time.monotonic() < deadline:
                self.lock.wait(timeout=min(5.0, max(0.05, deadline - time.monotonic())))
            if self.turn == turn:           # очікування власника в бюджет часу не йде (AH-239)
                self.waited += max(0.0, self.reg.now() - began)
        with self.lock:                             # відповідь саме записується — дочекатись її, а не відмовляти поверх
            late = time.monotonic() + 5.0
            while not p["done"] and p.get("claimed") and time.monotonic() < late:
                self.lock.wait(timeout=0.1)
        if not p["done"]:
            self._settle(p, False, "Власник не відповів за годину.", "mozok", forced=True)
        with self.lock:
            self.pending.pop(req, None)
        files, place = self._touches(tool, data) if p["allow"] else [], self.reg.place      # поки картка чекала, файл могла змінити людина: скасування поверне її версію
        if place is not None and files:
            place.aside.yes("keep", chat=self.meta["id"], files=files, cwd=self.meta.get("cwd") or DEFAULT_CWD)      # не відповіли — слід у журналі, правці це не заважає
        elif files:
            for one in files:
                agent_guard.keep_before(str(self.undo_dir), "Edit", {"file_path": one}, self.meta.get("cwd") or DEFAULT_CWD)
        out = {"allow": p["allow"], "message": p["message"]}
        if p["allow"] and p.get("answers"):         # відповіді їдуть агентові у вхідних даних інструмента — так їх чекає CLI
            out["input"] = {**p["raw"], "answers": p["answers"]}
        return out

    def _touches(self, tool: str, data) -> list[str]:
        """Файли, які змінить дозволений виклик."""
        path = (data.get("file_path") or data.get("notebook_path")) if tool in FILE_TOOLS and isinstance(data, dict) else None
        return [path] if isinstance(path, str) else []

    def _settle(self, p: dict, allow: bool, message: str, by: str, always: bool = False, answers: dict | None = None,
                until: float | None = None, claimed: bool = False, forced: bool = False):
        """Закрити запит. Запит, який уже взяла відповідь власника (`claimed`), інші шляхи не чіпають — окрім
        примусового закриття, коли та відповідь зависла."""
        with self.lock:
            if p["done"] or (p.get("claimed") and not claimed and not forced):
                return
            p.update(done=True, allow=allow, message=message, answers=answers, by=by)
        self.emit("answer", req=p["req"], allow=allow, by=by, **({"message": message} if message and not allow else {}),
                  **({"always": True} if always else {}), **({"until": until} if until else {}),
                  **({"answers": answers} if answers else {}))

    @staticmethod
    def _answers(p: dict, given) -> dict:
        """Відповіді на питання агента: на кожне питання — рядок (вибраний варіант, кілька через кому або свій текст)."""
        if not isinstance(given, dict):
            raise ChatError("Відповідь не розібрано.")
        out = {}
        for k, q in enumerate(questions_of(p["raw"])):
            text = q["question"]
            val = given.get(str(k), given.get(text))    # спершу номер: питання може й саме зватися «1»
            if isinstance(val, list):
                val = ", ".join(str(v).strip() for v in val if str(v).strip())
            val = str(val or "").strip()[:MAX_ANSWER]
            if not val:
                raise ChatError("Дайте відповідь на кожне питання або пропустіть їх усі.")
            out[text] = f"{out[text]}; {val}" if text in out else val      # два однакові питання: агентові — обидві відповіді
        return out

    def _temp(self) -> dict:
        """Живі тимчасові дозволи {інструмент: до якого часу}; прострочені й неможливі не рахуються, а з файла зникають із наступною зміною. Дозвіл, якому
        лишилось більше за найдовший можливий термін, — ознака переведеного назад годинника: він не діє."""
        with self.lock:
            have = self.meta.get("allow_until")
            if not isinstance(have, dict) or not have:
                return {}
            now = self.reg.now()
            live = {k: v for k, v in have.items() if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
                    and now < v <= now + MAX_RULE_MINUTES * 60 + 60}
            return dict(live)

    def answer(self, req: str, allow: bool, message: str, by: str, always: bool = False, answers=None,
               minutes: int | None = None) -> str | None:
        """Відповідь власника. `always` разом із дозволом — правило: цей інструмент (для командного рядка — ця команда,
        chat_rules.py) у цій розмові більше не питає.
        `minutes` разом із дозволом — те саме, але на час (AH-240): після нього агент знову питає. Стале правило
        сильніше за тимчасове; тимчасове можна лише подовжити.
        На питання агента (AH-222) відповідь — `answers`; відмова означає «пропустити питання».
        Повертає правило або назву інструмента, якщо з'явилось нове правило."""
        with self.lock:                             # хто перший узяв запит, той і відповідає: друга відповідь не пройде
            p = self.pending.get(req)
            if p is None or p["done"] or p.get("claimed"):
                raise ChatError("Цей запит уже неактуальний.")
            p["claimed"] = True
        try:
            if p.get("question"):
                if not allow:
                    return self._settle(p, False, (message or "").strip()[:500] or "Власник пропустив питання: вирішуй сам або спитай інакше.", by, claimed=True)
                return self._settle(p, True, "", by, answers=self._answers(p, answers), claimed=True)
            if p.get("plan"):                       # план: «так» або «доопрацюй»; правил тут не буває
                if not allow:
                    remarks = (message or "").strip()[:2000]
                    return self._settle(p, False, PLAN_BACK + ("\n\nЗауваження власника:\n" + remarks if remarks else ""), by, claimed=True)
                self._settle(p, True, "", by, claimed=True)
                with self.lock:                     # лише коли згода справді дійшла до CLI (а не запізнилась за годину очікування)
                    landed = p["done"] and p["allow"]
                    # CLI після згоди сам виходить із режиму плану й далі питає про кожну зміну;
                    # наступний запуск процесу має бути в тому самому режимі
                    left = landed and not p.get("sub") and self.meta.get("mode") == "plan"
                    if left:
                        self.meta["mode"] = "manual"
                if not landed:
                    raise ChatError("Цей запит уже неактуальний.")
                if left:
                    self.reg.save()
                    self.touch()
                return None
            tool, name = p.get("hour") or "", p.get("rule") or ""
            if p.get("once"):                       # старе вікно могло надіслати «завжди»: дозвіл діє лише на цей раз
                always, minutes = False, None
            minutes = None if always else rule_minutes(minutes)
            always = always and bool(name)          # задовгу команду назавжди не дозволити: лише цього разу
            rule, until = False, None
            self.reg.verify_rules()
            with self.reg.perms.lock, self.lock:    # правила читаються й пишуться під одним замком — зняте чи відкинуте печаткою не воскресне
                fixed, temp = list(self.meta.get("allow") or []), self._temp()
                if allow and always and name not in fixed and len(fixed) < MAX_RULES:
                    rule = True
                    self.meta["allow"] = sorted([*fixed, name])
                    self.meta["allow_until"] = {k: v for k, v in temp.items() if k != name}
                elif allow and minutes and tool and tool not in fixed and (tool in temp or len(temp) < MAX_RULES):
                    until = max(temp.get(tool, 0), round(self.reg.now() + minutes * 60))
                    self.meta["allow_until"] = {**temp, tool: until}
            if rule or until:
                self.reg.save()
            if rule:                                # доручення запам'ятовує сталий дозвіл для наступних запусків (AH-295)
                self.reg.rule_changed(self, name, True, by)
                if name not in (self.meta.get("allow") or []):      # тим часом правило зняли: доручення теж не має його лишити
                    self.reg.rule_changed(self, name, False, by)
            self._settle(p, bool(allow), (message or "").strip()[:500] or ("" if allow else "Власник відмовив у цій дії."), by, rule,
                         until=until, claimed=True)
            return name if rule else tool if until else None
        except BaseException:
            with self.lock:
                if not p["done"]:
                    p["claimed"] = False
            raise

    def forget(self, tool: str, by: str = "ui") -> bool:
        """Зняти правило (інструмент або команда) — стале «завжди дозволяти» чи тимчасове."""
        self.reg.verify_rules()
        with self.reg.perms.lock, self.lock:
            have, temp = self.meta.get("allow") or [], self._temp()
            if tool not in have and tool not in temp:
                return False
            self.meta["allow"] = [x for x in have if x != tool]
            self.meta["allow_until"] = {k: v for k, v in temp.items() if k != tool}
        self.reg.save()
        if tool in have:                            # тимчасовий дозвіл доручення не стосується
            self.reg.rule_changed(self, tool, False, by)
        self.touch()
        return True
