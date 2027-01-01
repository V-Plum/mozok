"""Розмова з Codex, що має роль (AH-301): запуск, нагляд за подіями й «питати про кожну команду».

Рубежі, від найближчого до Codex:
  * вимкнені можливості й чужі сервери MCP (codex_roles.flags / config): зайвого інструмента в розмові немає;
  * хук codex_guard.py --role: білий перелік, невідоме — відмова; для «Майстра» він сам питає людину про кожну команду;
  * шлюз Mozok: місток MCP цієї розмови називає її ядру, тож mozok_* обмежено роллю;
  * події ходу (`_role_watch`): почалось те, чого роль не має, або команда без згоди людини — процес зупиняється.

Про команду «Майстра» питають двічі: наш хук і сам Codex. Людина бачить одну картку: згоду, дану хукові, зараховано й
Codex, коли він просить рівно те саме — ту саму команду дослівно, у звичайній оболонці системи, у теці розмови, без ширших прав
і без повтору поза пісочницею. Хук теки й оболонки не бачить, тож будь-яка розбіжність — ще одна картка, вже з ними.
"""
from __future__ import annotations
import os
import pathlib
import re
import threading

from . import agent_roles, codex_roles, codex_shell
from .agents import DEFAULT_CWD
from .chat_base import ROLE_MODES, ChatError

LATE = 5.0                               # с: за стільки Codex мав би спитати про команду, яку почав
HOOK_WAIT = 3700                         # с: довше, ніж людина може думати (3600). Не встиг би хук — Codex виконав би команду без нього
OTHER = "Codex виконав не ту команду або не в тій теці, на які ви погодились, тож розмову зупинено."
_NAME = re.compile(r"[A-Za-z0-9_-]+")
_HOOKS_OFF = ("preToolUse", "permissionRequest", "preModelRequest", "postModelRequest")      # ті, що можуть змінити дію або те, що бачить модель
_BASE = ("model_instructions_file", "experimental_instructions_file", "instructions")      # свій базовий промпт у config.toml: про нього Codex не повідомляє


class CodexRole:
    """Частина CodexChat: усе, що робить роль. Без ролі жоден метод нічого не змінює."""

    def _role(self) -> str:
        return agent_roles.role_of(self.meta) or (codex_roles.ERRAND if self.is_errand() else "")

    def _role_start(self) -> None:
        role = self._role()
        if role and not codex_roles.known(role):
            raise ChatError("Цієї ролі розмова з Codex не має. Створіть нову розмову.")
        self._agreed: dict[str, tuple[str, bool]] = {}      # номер дії → (команда, на яку людина погодилась у відповідь хукові; чи питав про неї й сам Codex)
        self._denied: set[str] = set()          # відмовлені команди: у стрічці вже є картка з відповіддю
        self._granted: set[str] = set()         # правки, дозволені людиною

    def _role_mode(self) -> str:
        mode = self.meta.get("mode") or "manual"
        return mode if not self._role() or mode in ROLE_MODES else "manual"

    # ---- запуск ----
    def _role_hook(self) -> str:
        """Чим доповнити команду хука. Ключ розмови лежить у файлі, закритому від агента: у командному рядку його було б видно."""
        role = self._role()
        if not role:
            return ""
        import base64
        path = base64.urlsafe_b64encode(str(self.reg.perm_config(self)).encode("utf-8")).decode("ascii")
        errand = f" --errand {base64.urlsafe_b64encode(str(self.meta.get('cwd') or DEFAULT_CWD).encode('utf-8')).decode('ascii')}" if self.is_errand() else ""
        return f" --role {agent_roles.wire(role)}{' --plan' if self._role_mode() == 'plan' else ''}{errand} --ask {path}"

    def _role_hooks(self, rows: list[dict]) -> dict:
        """Власні хуки користувача: один міг би переписати команду після згоди людини, інший — погодитись за неї. У розмові з роллю їх вимкнено.
        У розмові з чужим пристроєм — усі до одного: хук початку сесії дописує в розмову слова користувача, а хук запиту виконався б на чужому тексті."""
        role = self._role()
        rows = [h for h in rows if role and (role in codex_roles.BARE or h.get("eventName") in _HOOKS_OFF) and h.get("enabled") is not False]
        if any(h.get("isManaged") or not h.get("key") for h in rows):
            if role in codex_roles.BARE:
                raise ChatError("У Codex є хук організації, який міг би додати своє в розмову з пристроєм, і вимкнути його не можна; розмову не почато.")
            raise ChatError("У Codex є хук організації, який може відповідати на запити замість вас, і вимкнути його не можна; розмову з роллю не почато.")
        return {h["key"]: {"enabled": False} for h in rows}

    def _role_bridge(self) -> dict | None:
        """Mozok для розмови з роллю — завжди наш місток, навіть коли скіли вимкнено; ключ він отримає окремо (`_role_thread`).
        Не отримає — ядро відмовить йому: розмова без ключа не стає «агентом без ролі»."""
        if not self._role():
            return None
        from . import skills
        b = skills.bridge(self.reg.core_url, "Codex", self.reg.place.token_file if self.reg.place is not None else "")
        b["env"]["MOZOK_CHAT"] = self.meta["id"]
        return b

    def _role_thread(self, proc, cwd: str, wait: float) -> dict:
        """Доповнення до запиту, що відкриває розмову: {config, developerInstructions}."""
        role = self._role()
        if not role:
            return {}
        got = self._call(proc, "config/read", {"cwd": cwd, "includeLayers": False}, wait)
        cfg = (got or {}).get("config") or {}
        have = cfg.get("mcp_servers") or {}
        if role in codex_roles.BARE and any(cfg.get(k) for k in _BASE):
            raise ChatError("У налаштуваннях Codex задано власні інструкції (model_instructions_file), а запитання з пристрою їх бачити не має. " + self._way_out("Приберіть їх із config.toml"))
        if not isinstance(have, dict) or any(not _NAME.fullmatch(str(n)) for n in have):      # назву, яку не вписати в налаштування, не вимкнути
            raise ChatError("Не вдалося вимкнути чужі сервери MCP для розмови з роллю; розмову не почато.")
        if codex_roles.search(role) == "disabled" and cfg.get("web_search") not in (None, "disabled"):      # про пошук Codex не питає: або його немає, або немає розмови
            raise ChatError("Налаштування Codex вмикають пошук в інтернеті, якого роль цієї розмови не має; розмову не почато.")
        words = codex_roles.ERRAND_WORDS if role == codex_roles.ERRAND else codex_roles.role_words(role, agent_roles.get(role)["prompt"])
        return {"config": {**codex_roles.config(have), "mcp_servers.mozok.env.MOZOK_CHAT_KEY": self.key}, "developerInstructions": codex_roles.prompt(role, words, self._role_mode() == "plan")}

    def _role_sources(self, got: dict) -> None:
        """Запитання голосу надсилає пристрій, який міг потрапити в чужі руки, а файл інструкцій користувача (~/.codex/AGENTS.md) Codex
        додає до кожної розмови, і вимкнути його не можна. Codex сам каже, що додав: є хоч щось або не сказав — розмови немає."""
        if self._role() in codex_roles.BARE and got.get("instructionSources") != []:
            raise ChatError("Codex додає до кожної розмови ваш файл інструкцій AGENTS.md, а запитання з пристрою його бачити не має. "
                            + self._way_out("Приберіть файл AGENTS.md з теки .codex"))

    def _way_out(self, fix: str) -> str:
        return fix + (" або виберіть у налаштуваннях, що відповідає Claude Code." if self.reg.exe() else ".")

    def _role_said(self, text: str) -> str:
        """«$назва» у тексті вмикає вміння користувача: у запитанні з пристрою це лише слова."""
        return re.sub(r"\$(?=\S)", "$ ", text) if self._role() in codex_roles.BARE else text

    # ---- нагляд ----
    def _role_watch(self, it: dict, over: bool) -> bool:
        """Чи йде подія далі. Ні — хід зупинено: сталося те, чого роль не має."""
        role = self._role()
        if not role:
            return True
        kind, tid = it.get("type"), str(it.get("id") or "")
        if not codex_roles.item_ok(role, it):
            self._halt_unsafe("Codex почав дію, якої роль цієї розмови не має, тож розмову зупинено.")
            return False
        if kind == "commandExecution":
            with self.lock:
                got = self._agreed.pop(tid, None) if over else self._agreed.get(tid)
            if got is None:
                self._halt_unsafe("Codex почав команду без вашої згоди, тож розмову зупинено.")
                return False
            if not got[1] and it.get("status") != "declined" and not (self._same_command(it.get("command"), got[0]) and self._same_folder(it.get("cwd"))):
                if over:
                    self._halt_unsafe(OTHER)
                    return False
                t = threading.Timer(LATE, self._role_late, (self.proc, tid))      # зараз Codex ще може спитати сам; не спитає — команда вже виконується
                t.daemon = True
                t.start()
        elif kind == "fileChange" and over and it.get("status") != "declined":
            with self.lock:
                fine = tid in self._granted
                self._granted.discard(tid)
            if not fine:
                self._halt_unsafe("Codex змінив файли без вашої згоди, тож розмову зупинено.")
        return True

    def _role_late(self, proc, tid: str) -> None:
        with self.lock:
            silent = self.proc is proc and self._agreed.get(tid, ("", True))[1] is False
        if silent:
            self._halt_unsafe(OTHER)

    def _typed_in(self, p: dict) -> None:
        """Ввід у запущену програму: хука він не кличе, тож не має його бути в жодній розмові (AH-341). Ctrl+C — не ввід: так агент зупиняє своє."""
        if str(p.get("stdin") or "").strip("\x03"):
            self._halt_unsafe("Codex вводив текст у запущену програму без вашої згоди, тож розмову зупинено.")

    @staticmethod
    def _same_command(line, agreed: str) -> bool:
        """Чи це рівно та команда, яку людина бачила, у звичайній оболонці системи — і з позначкою, яку поставив хук."""
        return codex_shell.exact(line) == (codex_shell.DEFAULT, codex_roles.MARK + agreed)

    def _role_shown(self, line) -> tuple[str, str] | None:
        """Команда для стрічки й картки — без позначки хука. None — показати рядок запуску як є."""
        got = codex_shell.exact(line) if self._role() else None
        return None if not got else (got[0], got[1].removeprefix(codex_roles.MARK)) if got[0] == codex_shell.DEFAULT else got

    def _same_folder(self, cwd) -> bool:
        home = self.meta.get("cwd") or DEFAULT_CWD
        if not isinstance(cwd, str) or not cwd:
            return False
        if self.reg.place is not None:
            return cwd.rstrip("/") == home.rstrip("/")
        norm = lambda p: os.path.normcase(str(pathlib.Path(p).resolve()))      # noqa: E731
        return norm(cwd) == norm(home)

    # ---- згода ----
    def ask_from_cli(self, tool: str, data, tool_id) -> dict:
        """Запит хука про команду «Майстра»."""
        got = super().ask_from_cli(tool, data, tool_id)
        if self._role() and isinstance(tool_id, str) and tool_id:
            with self.lock:
                if got.get("allow"):
                    self._agreed[tool_id] = (str(data.get("command") if isinstance(data, dict) else ""), False)
                else:
                    self._denied.add(tool_id)
        return got

    def _role_agreed(self, p: dict) -> bool:
        """Чи це той самий запит, на який людина щойно погодилась у відповідь хукові. Згода діє на один запит."""
        if not self._role():
            return False
        if p.get("kind") not in (None, "command") or p.get("networkApprovalContext"):      # це не про саму команду: про неї Codex ще не питав
            return False
        tid = str(p.get("itemId") or "")
        plain = p.get("environmentId") in (None, "local") and self._same_folder(p.get("cwd")) \
            and not any(p.get(k) for k in ("approvalId", "additionalPermissions", "reason"))
        with self.lock:
            agreed, asked = self._agreed.get(tid, ("", True))
            if asked:
                return False
            self._agreed[tid] = (agreed, True)
        return plain and self._same_command(p.get("command"), agreed)

    def _role_granted(self, tid) -> None:
        if self._role() and tid:
            with self.lock:
                self._granted.add(str(tid))
