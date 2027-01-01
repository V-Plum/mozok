"""Розмова з Codex у тій самій оболонці, що й із Claude Code (AH-237).

Процес — офіційний `codex app-server`: той самий CLI під підпискою ChatGPT, що говорить рядками JSON по stdio (так
із ним працює і розширення VS Code). Стрічка, картки дозволів, черга, бюджет, скасування правок — спільні, з chats.py;
тут лише переклад: запити «почати хід», «додати до ходу», «перервати», події ходу й запити дозволів.

Правила, які тримає цей файл:
- вхід — лише через ChatGPT; ключів API немає ні в оточенні, ні в налаштуваннях процесу;
- без запобіжника Mozok (codex_guard.py) розмова не починається. Codex виконує лише хуки, яким довіряють, тож довіра
  дається рівно нашому — за відбитком, який назвав сам Codex. Не спрацював у ході або команда пішла без його
  відповіді — процес зупиняється;
- назва інструмента, для якого власник натискає «завжди дозволяти», стала й означає рівно те, що на кнопці: мережа,
  запис у цілу теку й розширені права — окремі назви, а не «Bash» чи «Edit»;
- незнайомий запит від Codex дістає відмову;
- розмова з роллю (AH-235, AH-301) додатково звужена: chat_codex_role.py.

Режими: «питати» — пісочниця лише для читання, решта через запит; «правки без запиту» — запис у теці розмови без
запиту, поза нею — запит; «план» — лише читання; «авто» — те саме, що правки без запиту, але дозволи розглядає сам Codex.
"""
from __future__ import annotations
import base64
import collections
import itertools
import json
import os
import pathlib
import re
import secrets
import threading

from . import agent_guard, codex_guard, codex_roles, difftext
from .agents import DEFAULT_CWD, _py
from .chats import TEXT_CAP, Chat, ChatError, _count, brief, result_text
from .chat_codex_role import HOOK_WAIT, CodexRole
from .codex_cli import CLIENT, login_problem
from .codex_shell import shell_of
from .skills import codex_mcp
from .chat_codex_ask import CodexAsk, _edit_input
from .chat_codex_wire import CodexWire

HANDSHAKE = 40.0              # с на кожну відповідь під час запуску: Codex піднімає сервери MCP користувача
RULES = {                     # режим Mozok → (пісочниця, коли питати, хто відповідає)
    "manual": ("read-only", "on-request", "user"),
    "acceptEdits": ("workspace-write", "on-request", "user"),
    "plan": ("read-only", "never", "user"),
    "auto": ("workspace-write", "on-request", "auto_review"),
}
_GONE = re.compile(r"no rollout found|(?:thread|conversation|session)\b.{0,80}\bnot found", re.I | re.S)
_PLAN = {"inProgress": "in_progress", "completed": "completed", "pending": "pending"}


def edits_of(item) -> list[dict]:
    """Файли правки: [{path, kind, to, diff}]; незрозуміле — порожньо."""
    out = []
    for c in item.get("changes") or [] if isinstance(item, dict) else []:
        path = c.get("path") if isinstance(c, dict) else None
        kind = c.get("kind") if isinstance(c, dict) else None
        if not isinstance(path, str) or not path:
            return []
        kind = kind if isinstance(kind, dict) else {"type": str(kind or "update")}
        to = kind.get("move_path")
        out.append({"path": path, "kind": str(kind.get("type") or "update"), "to": to if isinstance(to, str) else "", "diff": c.get("diff")})
    return out


class CodexChat(CodexRole, CodexAsk, CodexWire, Chat):
    PROVIDER, CLI = "codex", "Codex"

    def __init__(self, reg, meta: dict):
        super().__init__(reg, meta)
        self._ids = itertools.count(1)          # номери запитів не повторюються й між процесами
        self._calls: dict[int, dict] = {}       # запит → {done, result, error, then}
        self._start_lock, self._hand_lock = threading.Lock(), threading.Lock()
        self._ready = None                      # процес, що пройшов рукостискання
        self._thread = self._turn_id = ""
        self._said: dict[int, dict] = {}        # повідомлення, яких агент ще не взяв: seq → {input, turn}
        self._items: dict[str, dict] = {}       # розпочаті правки й виклики MCP: дані для карток дозволу
        self._subs: dict[str, str] = {}         # розмова підагента → id виклику, що її відкрив
        self._out = 0                           # токенів відповіді за хід
        self._why = ""                          # остання остаточна помилка ходу
        self._gone: collections.deque = collections.deque(maxlen=64)      # ходи, що вже скінчились: запізніла відповідь їх не оживить
        self._guarded: collections.deque = collections.deque(maxlen=512)  # виклики, на які запобіжник відповів
        self._sub_turns: dict[str, str] = {}    # розмова підагента → його хід, що триває

    # ---- запуск ----
    def argv(self) -> list[str]:
        exe = self.reg.codex.exe() if self.reg.codex is not None else None
        if not exe:
            raise ChatError("Codex не знайдено на цьому комп'ютері.")
        script = pathlib.Path(codex_guard.__file__).resolve()
        undo = base64.urlsafe_b64encode((str(self.undo_dir) if self.reg.place is None else self.reg.place.undo_folder(self.meta["id"])).encode("utf-8")).decode("ascii")
        # Codex виконує команду хука через PowerShell: без «&» шлях у лапках був би рядком, а не програмою.
        call = ("& " if os.name == "nt" else "") + " ".join(f'"{x}"' for x in (_py(), script, self.reg.agent_state))
        out, role, more = [exe, "app-server"], self._role(), self._role_hook()
        for event, flag, rest, wait in (("PreToolUse", "--undo", more, HOOK_WAIT if more else 15), ("PostToolUse", "--undo-after", "", 15)):
            out += ["-c", f'hooks.{event}=[{{matcher="*",hooks=[{{type="command",command={json.dumps(f"{call} {flag} {undo}{rest}")},timeout={wait}}}]}}]']
        out += codex_roles.flags(role) if role else ["-c", codex_roles.NO_TYPING]
        bridge = self._role_bridge()
        if bridge or self.reg.kit is not None:
            mcp = codex_mcp(bridge) if bridge else self.reg.kit.codex_args()
            if mcp:                             # дії Mozok питають власника самі, у шлюзі: двічі питати не треба
                out += mcp + ["-c", 'mcp_servers.mozok.default_tools_approval_mode="approve"']
        return out

    def start(self):
        with self._start_lock:                  # друге одночасне повідомлення чекає на кінець рукостискання
            if self.alive() and self._ready is self.proc:
                return
            if self.alive():
                self.stop()
            with self.lock:
                self._turn_id, self._thread, self._ready = "", "", None
                self._items, self._subs, self._said, self._why = {}, {}, {}, ""
                self._sub_turns = {}
                self._gone.clear()
                self._guarded.clear()
            self._role_start()
            super().start()
            self.replays = True                 # Codex підтверджує кожне взяте повідомлення: непідтверджене — не взяте
            proc = self.proc
            try:
                self._handshake(proc)
            except BaseException as e:
                if self.proc is proc:
                    self.stop()
                if isinstance(e, (OSError, AttributeError, ValueError)):
                    raise ChatError("Codex не запустився; спробуйте ще раз.") from e
                if "unknown configuration field" in str(e):      # інша версія не знає налаштування, без якого запобіжник неповний
                    raise ChatError("Ця версія Codex не знає одного з налаштувань, якими Mozok обмежує агента; розмову не почато. Оновіть Codex і Mozok.") from e
                raise
            self._ready = proc

    def _drop(self):
        with self.lock:                         # процесу немає — немає і його ходів: інакше розмова лишилась би «зайнятою»
            self._turn_id, self._sub_turns = "", {}
        super()._drop()

    def _handshake(self, proc):
        cwd = self.meta.get("cwd") or DEFAULT_CWD
        self._call(proc, "initialize", CLIENT, HANDSHAKE)
        self._write(proc, {"method": "initialized"})
        problem = login_problem(self._call(proc, "account/read", {"refreshToken": False}, HANDSHAKE))
        if problem:
            raise ChatError(problem)
        trust = self._trust(self._call(proc, "hooks/list", {"cwds": [cwd]}, HANDSHAKE))
        mode, role = self._role_mode(), self._role()
        sandbox, when, who = codex_roles.rules(role) if role else RULES.get(mode, RULES["manual"])
        extra = self._role_thread(proc, cwd, HANDSHAKE)
        params = {"cwd": cwd, "sandbox": sandbox, "approvalPolicy": when, "approvalsReviewer": who, "modelProvider": "openai",
                  # мережу й зайві теки, дозволені у власних налаштуваннях Codex, розмова Mozok не успадковує
                  "config": {"hooks.state": trust, "sandbox_workspace_write.network_access": False, "sandbox_workspace_write.writable_roots": [], **extra.pop("config", {})}, **extra, **({"model": self.meta["model"]} if self.meta.get("model") else {})}
        old = self.meta.get("thread")
        if old:
            try:
                got = self._call(proc, "thread/resume", {**params, "threadId": old, "excludeTurns": True}, HANDSHAKE)
            except ChatError as e:
                if not _GONE.search(str(e)):
                    raise
                raise ChatError("У Codex цієї розмови вже немає, продовжити її не можна. Зробіть від неї гілку: нова розмова почнеться з переказу.") from e
        else:
            got = self._call(proc, "thread/start", params, HANDSHAKE)
        thread = (got.get("thread") or {}).get("id") if isinstance(got, dict) else None
        if not isinstance(thread, str) or not thread:
            raise ChatError("Codex не відкрив розмову.")
        # тіснішу пісочницю, ніж просили (вимога організації), приймаємо; ширшу — ні
        limits = got.get("sandbox") or {}
        box = limits.get("type")
        if limits.get("networkAccess") not in (None, False) or not all(isinstance(r, str) and self._own_root(r, cwd, self.reg.place) for r in limits.get("writableRoots") or []) \
                or box not in ("readOnly", {"workspace-write": "workspaceWrite"}.get(sandbox)) or got.get("approvalPolicy") != when or got.get("approvalsReviewer") != who \
                or got.get("modelProvider") != "openai":
            raise ChatError("Codex не прийняв режим дозволів Mozok (його змінюють власні налаштування Codex); розмову не почато.")
        self._role_sources(got)
        with self.lock:
            self._thread = thread
            self.info.update(model=got.get("model"), mode=self.meta.get("mode"), commands=[], mcp=self.info.get("mcp") or [])

    @staticmethod
    def _own_root(root: str, cwd: str, place=None) -> bool:
        """Тека, у яку пісочниця пускає писати: у межах теки розмови або власна тека пам'яті Codex."""
        if place is not None:
            return place.inside(root, cwd) or place.inside(root, place.home + "/.codex/memories")
        return agent_guard.inside(root, cwd) or agent_guard.inside(root, str(pathlib.Path(os.environ.get("CODEX_HOME") or pathlib.Path.home() / ".codex") / "memories"))

    def _trust(self, listed) -> dict:
        """Довіра рівно нашим двом хукам. Немає хоч одного — запобіжника немає, розмови теж."""
        rows = [h for e in (listed.get("data") or [] if isinstance(listed, dict) else []) if isinstance(e, dict) for h in e.get("hooks") or [] if isinstance(h, dict)]
        name = pathlib.Path(codex_guard.__file__).name
        ours = [h for h in rows if h.get("source") == "sessionFlags" and h.get("handlerType") == "command" and name in str(h.get("command") or "")
                and h.get("enabled") is not False and h.get("key") and h.get("currentHash")]
        if not {"preToolUse", "postToolUse"} <= {h.get("eventName") for h in ours}:
            raise ChatError("Codex не прийняв запобіжник Mozok (файли з ключами були б відкриті агентові); розмову не почато. Можливо, хуки вимкнено в налаштуваннях Codex.")
        return {**{h["key"]: {"trusted_hash": h["currentHash"]} for h in ours}, **self._role_hooks([h for h in rows if h not in ours])}

    # ---- події ходу ----
    def _take(self, proc, msg):
        if self.proc is not proc or not isinstance(msg, dict):      # хвіст зупиненого процесу
            return
        method, rid = msg.get("method"), msg.get("id")
        if method is None:
            with self.lock:
                c = self._calls.get(rid) if isinstance(rid, int) else None
            if c is None:
                return
            if "error" not in msg and c["then"] is not None:
                c["then"](msg.get("result"))
            with self.lock:
                c.update(done=True, result=msg.get("result"), error=msg.get("error"))
                if c["loose"]:
                    self._calls.pop(rid, None)
                self.lock.notify_all()
        elif rid is not None:                   # Codex питає нас: власник може думати годину, читач на нього не чекає
            threading.Thread(target=self._decide, args=(proc, rid, str(method), msg.get("params") or {}), daemon=True).start()
        else:
            self.handle(msg)

    def _begin(self, turn: str):
        """Хід почався: про це кажуть і відповідь на запит, і подія — хто перший."""
        with self.lock:
            if not turn or self.proc is None or self._turn_id == turn or turn in self._gone:
                return
            self._turn_id, self._out, self._why = turn, 0, ""
            if not self.busy:
                self.busy, self.turn_since = True, round(self.reg.now(), 1)
                self.steps, self.over, self.waited = 0, None, 0.0
                self.turn += 1
            fresh = self.meta.get("thread") != self._thread
            if fresh:                           # лише тепер: розмову без жодного ходу Codex не зберігає, і продовжувати було б нічого
                self.meta.update(thread=self._thread, started=True)
        if fresh:
            self.reg.save()
        self._phase("waiting")

    def handle(self, m: dict):
        kind, p = m.get("method"), m.get("params")
        if not isinstance(p, dict):
            return
        thread = p.get("threadId")
        main = thread is None or thread == self._thread or not self._thread
        parent = "" if main else self._subs.get(str(thread)) or str(thread)
        if kind == "turn/started" and main:
            self._begin(str((p.get("turn") or {}).get("id") or ""))
        elif kind == "turn/completed" and main:
            self._ended(p.get("turn") or {})
        elif kind in ("turn/started", "turn/completed"):
            with self.lock:
                self._sub_turns.pop(str(thread), None)
                if kind == "turn/started" and (p.get("turn") or {}).get("id"):
                    self._sub_turns[str(thread)] = str(p["turn"]["id"])
                late = not self.busy
            if late:                            # почав, коли хід розмови вже скінчився
                self._halt_subs(self.proc)
        elif kind == "item/started":
            self._item(p.get("item") or {}, parent, False)
        elif kind == "item/completed":
            self._item(p.get("item") or {}, parent, True)
        elif kind == "item/agentMessage/delta" and main:
            with self.lock:
                self.partial += str(p.get("delta") or "")
                if self.phase.get("what") != "writing":
                    self.phase = {"what": "writing", "since": round(self.reg.now(), 1)}
                self.rev += 1
                self.lock.notify_all()
        elif kind == "turn/plan/updated" and main:
            todos = [{"content": str(s.get("step") or "")[:400], "status": _PLAN.get(s.get("status"), "pending")} for s in p.get("plan") or [] if isinstance(s, dict)]
            tid = "plan-" + secrets.token_hex(4)
            self.emit("tool", tool_id=tid, name="TodoWrite", input={"todos": todos[:24]})
            self.emit("tool_result", tool_id=tid, ok=True, text="", more=0)
        elif kind == "thread/tokenUsage/updated":
            u = p.get("tokenUsage") if isinstance(p.get("tokenUsage"), dict) else {}
            last = u.get("last") if isinstance(u.get("last"), dict) else {}
            self._out += _count(last.get("outputTokens"), 1, 10_000_000) or 0
            if main:
                with self.lock:
                    for key, v, low in (("context_tokens", last.get("inputTokens"), 1), ("context_window", u.get("modelContextWindow"), 1000)):
                        if _count(v, low, 10_000_000) is not None:
                            self.info[key] = v
                self.touch()
        elif kind == "account/rateLimits/updated":
            self.reg.codex.saw_limits(p)
            self.touch()
        elif kind == "mcpServer/startupStatus/updated" and p.get("name"):
            with self.lock:
                rows = {r["name"]: r for r in self.info.get("mcp") or []}
                rows[str(p["name"])] = {"name": str(p["name"]), "status": {"ready": "connected"}.get(p.get("status"), str(p.get("status") or ""))}
                self.info["mcp"] = list(rows.values())
            self.touch()
        elif kind == "error" and main and not p.get("willRetry"):
            self._why = str((p.get("error") or {}).get("message") or "")[:TEXT_CAP]
        elif kind == "hook/completed":
            self._hooked(p.get("run") or {})
        elif kind == "item/commandExecution/terminalInteraction":
            self._typed_in(p)

    def _hooked(self, run: dict):
        """Наш хук перед викликом: відмовив — видно у стрічці; не спрацював — далі без запобіжника не йдемо."""
        if run.get("source") != "sessionFlags" or run.get("eventName") != "preToolUse":
            return
        tid = str(run.get("id") or "").rpartition(":")[2]       # номер запуску хука закінчується номером виклику
        with self.lock:
            self._guarded.append(tid)
        said = " ".join(str(e.get("text") or "") for e in run.get("entries") or [] if isinstance(e, dict)).strip()[:400]
        if run.get("status") == "blocked" and self._role() and tid in self._denied:
            return
        if run.get("status") == "blocked":
            self.emit("note", text="Запобіжник Mozok не дав виконати дію агента." + (f" {said}" if said else ""))
        elif run.get("status") in ("failed", "stopped"):
            self._halt_unsafe("Запобіжник Mozok не спрацював, тож хід зупинено." + (f" {said}" if said else ""))

    def _halt_unsafe(self, why: str):
        self.emit("error", text=why)
        threading.Thread(target=self.stop, daemon=True).start()

    def _checked(self, it: dict):
        """Команда чи правка, що починається, мусить мати відповідь запобіжника; тека команди відома лише тут, хукові її не кажуть."""
        if it.get("source") in ("userShell", "unifiedExecInteraction"):
            return
        with self.lock:
            seen = str(it.get("id") or "") in self._guarded
        if not seen:
            self._halt_unsafe("Codex почав дію без запобіжника Mozok, тож розмову зупинено.")
        elif it.get("type") == "commandExecution" and self._closed(it.get("command"), it.get("cwd")):
            self._halt_unsafe("Команда зверталась до файлів із ключами Mozok, тож розмову зупинено.")
        elif it.get("type") == "fileChange" and self._locked(edits_of(it)):
            self._halt_unsafe("Правка стосувалась файлів із ключами Mozok, тож розмову зупинено.")

    def _locked(self, rows: list[dict]) -> bool:
        cwd = self.meta.get("cwd") or DEFAULT_CWD
        return any(agent_guard.blocked({"file_path": f}, self.reg.agent_state, cwd, "Edit") for e in rows for f in (e["path"], e["to"]) if f)

    def _closed(self, command, cwd) -> bool:
        return agent_guard.blocked({"command": shell_of(command)[1]}, self.reg.agent_state, cwd if isinstance(cwd, str) else "", "Bash")

    def _tool(self, tid, name: str, data, parent: str, diff: dict | None = None, count: bool = True):
        self.emit("tool", tool_id=tid, name=name, input=brief(data), **({"diff": diff} if diff else {}), **({"parent": parent} if parent else {}))
        if not parent:
            self._phase("tool", name=name)
        if count:
            with self.lock:
                self.steps += 1
            self.check_budget()

    def _done(self, tid, ok: bool, text: str, parent: str):
        if not parent and self.busy:
            self._phase("waiting")
        self.emit("tool_result", tool_id=tid, ok=ok, text=text[:TEXT_CAP], more=max(0, len(text) - TEXT_CAP), **({"parent": parent} if parent else {}))

    def _item(self, it: dict, parent: str, over: bool):
        kind, tid = it.get("type"), str(it.get("id") or "")
        if not over and kind in ("commandExecution", "fileChange"):
            self._checked(it)
        if not self._role_watch(it, over):
            return
        ok = it.get("status") in (None, "completed")
        if kind == "userMessage":
            seq = int(it["clientId"]) if str(it.get("clientId") or "").isdigit() else 0
            with self.lock:
                mine = next((o for o in self.owed if o[0] == seq), None) if not parent else None
                if mine is None:
                    return
                self.owed.remove(mine)
                self._said.pop(seq, None)
            if mine[1]:
                self.emit("taken", of=seq)
        elif kind == "agentMessage":
            if over and str(it.get("text") or "").strip():
                if not parent:
                    with self.lock:
                        self.partial = ""
                self.emit("text", text=it["text"], **({"parent": parent} if parent else {}))
        elif kind == "reasoning":
            if parent:
                return
            if not over:
                return self._phase("thinking")
            with self.lock:
                ph = dict(self.phase) if self.phase.get("what") == "thinking" else {}
            said = "\n\n".join(str(x) for x in (it.get("summary") or []) if x).strip()
            self.emit("thought", ms=round((self.reg.now() - ph["since"]) * 1000) if ph else None, **({"text": said[:TEXT_CAP]} if said else {}))
            self._phase("waiting")
        elif kind == "commandExecution":
            name, command = self._role_shown(it.get("command")) or shell_of(it.get("command"))
            if not over:
                return self._tool(tid, name, {"command": command}, parent)
            code = it.get("exitCode")
            text = str(it.get("aggregatedOutput") or "")
            if it.get("status") == "declined" and not text:
                text = "Команду не виконано: дозволу не дано."
            self._done(tid, ok and code in (0, None), text, parent)
        elif kind == "fileChange":
            rows = edits_of(it)
            if not over:
                with self.lock:
                    self._items[tid] = {"kind": kind, "edits": rows}
                for k, e in enumerate(rows):    # один виклик на кілька файлів: рядок на файл, а кроком є один раз
                    self._tool(f"{tid}#{k}" if k else tid, "Edit", _edit_input(e), parent, difftext.from_patch(e["path"], e["kind"], e["diff"]), count=not k)
                return
            with self.lock:
                began = (self._items.pop(tid, None) or {}).get("edits") or rows
            for k in range(max(1, len(began))):
                self._done(f"{tid}#{k}" if k else tid, ok, "" if ok else "Правку не застосовано.", parent)
        elif kind == "mcpToolCall":
            name = f"mcp__{it.get('server')}__{it.get('tool')}"
            if not over:
                with self.lock:
                    self._items[tid] = {"kind": kind, "server": it.get("server"), "name": name, "input": it.get("arguments")}
                return self._tool(tid, name, it.get("arguments"), parent)
            with self.lock:
                self._items.pop(tid, None)
            err, res = it.get("error"), it.get("result")
            text = str(err.get("message") or "") if isinstance(err, dict) else result_text(res.get("content")) if isinstance(res, dict) else ""
            self._done(tid, ok and not err, text, parent)
        elif kind == "webSearch":
            if over:                            # запит відомий лише наприкінці
                self._tool(tid, "WebSearch", {"query": str(it.get("query") or "")}, parent)
                self._done(tid, True, "", parent)
        elif kind == "imageView":
            if over:
                self._tool(tid, "Read", {"file_path": str(it.get("path") or "")}, parent)
                self._done(tid, True, "", parent)
        elif kind == "collabAgentToolCall":
            for t in it.get("receiverThreadIds") or []:
                self._subs.setdefault(str(t), tid)
            if it.get("tool") not in (None, "spawnAgent", "sendInput"):
                return                          # очікування й закриття підагентів — не окремі дії
            if not over:
                return self._tool(tid, "Agent", {"prompt": str(it.get("prompt") or "")}, parent)
            self._done(tid, ok, "", parent)
        elif kind == "contextCompaction" and not parent:
            if not over:
                return self._phase("compacting")
            with self.lock:
                pre = _count(self.info.pop("context_tokens", None), 1, 100_000_000)
                self.meta.pop("context_tokens", None)
            self._phase("waiting")
            self.emit("compact", **({"tokens": pre} if pre else {}))
        elif kind in ("dynamicToolCall", "imageGeneration"):
            if not over:
                return self._tool(tid, str(it.get("tool") or kind), it.get("arguments") or {}, parent)
            self._done(tid, ok, "", parent)

    def _ended(self, turn: dict):
        tid = str(turn.get("id") or "")
        with self.lock:
            if not tid or tid in self._gone or self._turn_id not in ("", tid):
                return
            self._turn_id = ""                  # про початок цього ходу ми могли ще й не чути: миттєва невдача
            self._gone.append(tid)
            for s in [s for s, r in self._said.items() if r["turn"] == tid and r["opened"]]:
                self._said.pop(s)               # ним хід почався й на ньому скінчився: повторювати означало б колесо
                self.owed = [o for o in self.owed if o[0] != s]
            self._items = {}
            waiting = [p for p in self.pending.values() if not p["done"]]
            left = any((self._said.get(s) or {}).get("turn") == tid for s, _q in self.owed)
        for p in waiting:                       # хід скінчився — питати вже нема про що
            self._settle(p, False, "Хід перервано.", "mozok")
        err = turn.get("error") if isinstance(turn.get("error"), dict) else {}
        fine = turn.get("status") == "completed"
        why = "" if fine else str(err.get("message") or self._why or ("Хід перервано." if turn.get("status") == "interrupted" else "Codex не зміг завершити хід."))
        self._finish(fine, why, ms=turn.get("durationMs"), out_tokens=self._out or None)
        with self.lock:
            if not self.owed:
                self._said = {s: r for s, r in self._said.items() if r["turn"] is None}
        if self._halt_subs(self.proc):
            self.emit("note", text="Хід скінчився, поки підагенти ще працювали: їх зупинено.")
        if left:
            threading.Thread(target=self._again, args=(tid,), daemon=True).start()
