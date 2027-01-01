"""Запити дозволу від Codex (AH-237): що саме він просить, картка для людини й відповідь його мовою.

Назва інструмента, для якого людина натискає «завжди дозволяти», стала й означає рівно те, що на кнопці: мережа, запис у цілу теку й
розширені права — окремі назви, а не «Bash» чи «Edit». Незнайомий запит дістає відмову.
"""
from __future__ import annotations
from . import difftext
from .chats import QUESTION_TOOL
from .codex_shell import shell_of

NETWORK_TOOL, FOLDER_TOOL, RIGHTS_TOOL, INPUT_TOOL = "CodexNetwork", "CodexFolderWrite", "CodexPermissions", "CodexInput"
REMOVE_TOOL = "CodexRemove"    # вилучити чи перейменувати файл: згода «завжди правити» цього не означає
REFUSED = "Власник відмовив у цій дії."


class _Edits(dict):
    """Дані правки для картки дозволу разом із готовим дифом усіх її файлів."""
    diff: dict | None = None
    paths: tuple = ()
    blind = False             # файл правлять, а що саме — Codex не показав


def _edit_input(e: dict) -> dict:
    return {"file_path": e["path"], **({"delete": True} if e["kind"] == "delete" else {}), **({"move_to": e["to"]} if e["to"] else {})}


class CodexAsk:
    """Частина CodexChat: запити дозволу й питання до людини."""

    # ---- дозволи ----
    def _diff(self, tool: str, data) -> dict:
        if isinstance(data, _Edits):
            return {"diff": data.diff} if data.diff else {}
        return {}

    def _touches(self, tool: str, data) -> list[str]:
        return list(data.paths) if isinstance(data, _Edits) else []

    def _reply(self, proc, rid, result=None, error: str = ""):
        try:
            if self.proc is proc:
                self._write(proc, {"id": rid, **({"error": {"code": -32601, "message": error}} if error else {"result": result})})
        except (OSError, AttributeError, ValueError):
            pass                                # процес зник — відповідати нікому

    def _decide(self, proc, rid, method: str, p: dict):
        try:
            result, error = self._decision(method, p)
        except Exception as e:                  # noqa: BLE001 — не розібрали запит: відмова, а не мовчання
            self.reg.log.warning("розмова %s: запит Codex %s не розібрано: %r", self.meta["id"], method, e)
            result, error = None, "refused"
        self._reply(proc, rid, result, error)

    def _decision(self, method: str, p: dict) -> tuple[dict | None, str]:
        tid = str(p.get("itemId") or "") or None
        why = {"reason": str(p["reason"])[:500]} if p.get("reason") else {}
        if method == "item/commandExecution/requestApproval":
            net = p.get("networkApprovalContext")
            if self._closed(p.get("command"), p.get("cwd")):
                self.emit("note", text="Запобіжник Mozok не дав виконати дію агента.")
                return {"decision": "decline"}, ""
            if self._role_agreed(p):
                return {"decision": "accept"}, ""
            name, command = self._role_shown(p.get("command")) or shell_of(p.get("command"))
            if isinstance(net, dict):
                name, data = NETWORK_TOOL, {"host": str(net.get("host") or ""), "protocol": str(net.get("protocol") or ""), "command": command, **why}
            elif not command.strip():
                if self.is_errand():            # ширші права без названої команди: людини поруч може не бути, а доручення обходиться без них
                    self.emit("note", text="Доручення просило ширших прав, не назвавши команди: відмовлено.")
                    return {"decision": "decline"}, ""
                name, data = RIGHTS_TOOL, {"kind": str(p.get("kind") or ""), **why}
            else:
                data = {"command": command, "cwd": str(p.get("cwd") or ""), **why}
                # Повтор поза пісочницею, інше середовище, ширші права: на картці видно, і дозвіл на звичайний запуск їх не покриває.
                data.update({name: p[k] if k != "approvalId" else True for k, name in (("approvalId", "retry"), ("environmentId", "environment"), ("additionalPermissions", "permissions"))
                             if p.get(k) and not (k == "approvalId" and p.get("kind") == "writeStdin")})     # ввід завжди має свій номер запиту: це не повтор
                if p.get("kind") == "writeStdin":       # ввід у вже запущену програму — не нова команда, і правило для команд його не покриває
                    name = INPUT_TOOL
            return {"decision": self._verdict(name, data, tid, p)}, ""
        if method == "item/fileChange/requestApproval":
            with self.lock:
                rows = list((self._items.get(tid or "") or {}).get("edits") or [])
            if not rows:                        # не видно, що саме зміниться, — показати власникові нічого
                self.emit("note", text="Codex просив дозволу на правку, не назвавши файлів: відмовлено.")
                return {"decision": "decline"}, ""
            if self._locked(rows):
                self.emit("note", text="Запобіжник Mozok не дав виконати дію агента.")
                return {"decision": "decline"}, ""
            rows.sort(key=lambda e: e["kind"] != "delete" and not e["to"])      # вилучення й перейменування — першими на картці
            data = _Edits(_edit_input(rows[0]) if len(rows) == 1 else {"files": [_edit_input(e) for e in rows]}, **why)
            root = p.get("grantRoot")
            if root and self.is_errand():       # доручення не отримує цілої теки: перевірка «лише своя тека, не налаштування» йде за кожним файлом
                self.emit("note", text="Доручення просило права писати в усю теку: відмовлено.")
                return {"decision": "decline"}, ""
            if root:                            # просять більше за саму правку: писати в усю теку до кінця сесії
                data["folder"] = str(root)
            data.paths = tuple(f for e in rows for f in (e["path"], e["to"]) if f)
            data.diff = self._joined(rows)
            data.blind = any(e["kind"] == "update" and not e["to"] and not str(e["diff"] or "").strip() for e in rows)      # AH-305: звідси такого не дозволити
            dark = any(str(e["diff"] or "").strip() and difftext.from_patch(e["path"], e["kind"], e["diff"]) is None for e in rows if e["kind"] != "delete")
            if dark or data.diff and (data.diff.get("cut") or data.diff.get("more")):      # диф показує не все: сам текст правки — поруч
                data["patch"] = "\n".join((f"*** {e['path']}\n" if len(rows) > 1 else "") + str(e["diff"]) for e in rows if e["kind"] != "delete")
            if data.diff and (set(data) - {"file_path"}):
                data.diff["cut"] = True         # картка показує поруч із дифом і решту: причину, теку, перейменування
            name = FOLDER_TOOL if root else REMOVE_TOOL if any(e["to"] or e["kind"] == "delete" for e in rows) else "Edit"
            said = self._verdict(name, data, tid, p)
            if said == "accept":
                self._role_granted(tid)
            return {"decision": said}, ""
        if method == "item/permissions/requestApproval":
            asked = p.get("permissions") if isinstance(p.get("permissions"), dict) else {}
            ok = not self.is_errand() and self._verdict(RIGHTS_TOOL, {**why, "permissions": asked}, tid, p) == "accept"
            return {"permissions": {k: v for k, v in asked.items() if v is not None} if ok else {}, "scope": "turn"}, ""
        if method == "mcpServer/elicitation/request":
            return self._elicit(p), ""
        if method == "item/tool/requestUserInput":
            return self._questions(p, tid), ""
        return None, f"{method} is not supported by Mozok"

    def _verdict(self, tool: str, data, tid, p: dict) -> str:
        """Питання власникові через спільну картку. Його пояснення відмови їде агентові окремим рядком: у відповіді для нього немає місця."""
        got = self.ask(tool, data, tid)
        if got["allow"]:
            return "accept"
        said = got.get("message") or ""
        if said == "Хід перервано.":
            return "cancel"
        with self.lock:
            thread, turn, proc = str(p.get("threadId") or self._thread), str(p.get("turnId") or self._turn_id), self.proc      # питав, може, підагент
        if said and said != REFUSED and turn and proc is not None:
            text = f"[Mozok] Дію «{tool}» відхилено. Власник пояснив: {said}" if not said.startswith("Власник ") else f"[Mozok] {said}"
            try:
                self._post(proc, "turn/steer", {"threadId": thread, "expectedTurnId": turn, "input": [{"type": "text", "text": text, "text_elements": []}]})
            except (OSError, AttributeError, ValueError):
                pass
        return "decline"

    @staticmethod
    def _joined(rows: list[dict]) -> dict | None:
        """Один диф на всю правку: картка дозволу показує кожен файл, якого вона торкнеться."""
        diffs = [(e, difftext.from_patch(e["path"], e["kind"], e["diff"])) for e in rows]
        if len(rows) == 1:
            return diffs[0][1]
        lines: list[str] = []
        for e, d in diffs:
            tail = {"add": " (новий)", "delete": " (вилучити)"}.get(e["kind"], "")
            lines += [f"@@ {e['path']}{tail}" + (f" → {e['to']}" if e["to"] else "") + " @@"] + (d["lines"] if d else [])
        shown = [d for _e, d in diffs if d]
        return {"path": f"{rows[0]['path']} (+{len(rows) - 1})", "lines": lines[:difftext.MAX_LINES], "new": False,
                "added": sum(d["added"] for d in shown), "removed": sum(d["removed"] for d in shown),
                "more": sum(d["more"] for d in shown) + max(0, len(lines) - difftext.MAX_LINES), **({"cut": True} if any(d.get("cut") for d in shown) else {})}

    def _elicit(self, p: dict) -> dict:
        no = {"action": "decline", "content": None, "_meta": None}
        meta = p.get("_meta") if isinstance(p.get("_meta"), dict) else {}
        server = str(p.get("serverName") or "")
        if meta.get("codex_approval_kind") != "mcp_tool_call" or p.get("url") or p.get("mode") not in (None, "form"):
            self.emit("note", text=f"Сервер MCP «{server[:80]}» хотів спитати власника власною формою; Mozok таких не показує, відмовлено.")
            return no
        with self.lock:
            live = [i for i in self._items.values() if i.get("kind") == "mcpToolCall" and i.get("server") == server]
        if len(live) == 1:
            name, data = live[0]["name"], live[0]["input"] if isinstance(live[0]["input"], dict) else {}
        else:                                   # не видно, котрий виклик: назва (і правило «завжди») — увесь сервер, як і написано на картці
            name, data = f"mcp__{server}", {"message": str(p.get("message") or "")}
        return {"action": "accept", "content": None, "_meta": None} if self._verdict(name, data, None, p) == "accept" else no

    def _questions(self, p: dict, tid) -> dict:
        qs = [q for q in p.get("questions") or [] if isinstance(q, dict) and q.get("id") and q.get("question")]
        if not qs or any(q.get("isSecret") for q in qs):       # секрет у стрічку розмови не просимо
            return {"answers": {}}
        rows = [{"question": q["question"], "header": str(q.get("header") or ""), "multiSelect": False,
                 "options": [{"label": str(o.get("label") or ""), "description": str(o.get("description") or "")} for o in q.get("options") or [] if isinstance(o, dict)]}
                for q in qs]
        got = self.ask(QUESTION_TOOL, {"questions": rows}, tid)
        said = (got.get("input") or {}).get("answers") or {} if got["allow"] else {}
        return {"answers": {q["id"]: {"answers": [said[q["question"]]]} for q in qs if said.get(q["question"])}}
