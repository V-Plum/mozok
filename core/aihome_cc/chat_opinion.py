"""Друга думка про запит дозволу всередині розмови (AH-328): команда, правка файла, план.

Запуск, межі й налаштування — спільні із запитами на дії Mozok (second_opinion.py); тут лише те, де такий запит живе. Він
існує, доки агент чекає відповіді, тож і думка лежить поруч із ним у пам'яті: у стрічку розмови, на диск і до агента вона
не потрапляє. Питає її лише кнопка: команд у розмові десятки, і кожна думка йде з підписки власника (рішення 01.01.2027).
"""
from __future__ import annotations

PREFIX = "ask:"                          # той самий номер, що у «Вхідних» і в Telegram: ask:<розмова>:<запит>
REPLACES = "A file with this name already exists: its whole content will be replaced."
BLIND = "The agent did not show what exactly changes in the file."


class ChatOpinions:
    """Запити розмов у вигляді, який розуміє second_opinion: get і note, як у переліку запитів на дії."""

    def __init__(self, facade):
        self.facade = facade

    def _find(self, rid: str):
        cid, _, req = rid.removeprefix(PREFIX).partition(":")
        chat = getattr(getattr(self.facade, "chats", None), "chats", {})[cid]
        return chat, chat.pending[req]

    def get(self, rid: str) -> dict:
        """KeyError — такого запиту вже немає."""
        chat, p = self._find(rid)
        data, shown = p.get("data"), p.get("shown") or {}
        args = dict(data) if isinstance(data, dict) else {"input": data}
        if getattr(data, "diff", None) and "patch" not in args:      # Codex: що зміниться, лежить поруч із даними, а не в них
            args["changes"] = getattr(data, "diff").get("lines")
        return {"id": rid, "chat": chat.meta["id"], "state": "decided" if p["done"] else "pending", "question": bool(p.get("question")),
                "title": "Agree to the plan and start working" if p.get("plan") else f"Use the tool {p.get('tool')}", "target": str(chat.meta.get("cwd") or ""),
                "summary": "", "tool": p.get("tool") or "", "args": args, "actor": "a scheduled errand" if chat.is_errand() else "a conversation with the owner",
                "effects": [{"note": x} for x in (REPLACES if shown.get("replaces") else "", BLIND if getattr(data, "blind", False) else "") if x],
                "opinion": p.get("opinion")}

    def note(self, rid: str, opinion: dict) -> None:
        chat, p = self._find(rid)
        with chat.lock:
            p["opinion"] = {k: v for k, v in opinion.items() if k != "why"}      # слова агента й так поруч, у розмові
        chat.touch()
