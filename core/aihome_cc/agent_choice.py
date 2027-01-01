"""Хто відповідає, коли людина не назвала агента (AH-345): «запитати про це», розбір оновлення, голос, нове доручення.

Одне місце на всі ці входи. Що вибрала людина в налаштуваннях — те й діє, доки той CLI стоїть на комп'ютері. Не вибирала —
перший, у якого виконано вхід; ще ніхто не ввійшов — перший установлений: його помилка сама скаже, що робити далі.
"""
from __future__ import annotations
import threading
import time

from . import setup_agent
from .agents import MODELS
from .chat_base import ChatError

KEY = "agents.provider"
PROVIDERS = ("claude", "codex")
AGAIN = 300.0                # с: як часто сторінка звіряє у фоні, хто увійшов


def pick(wanted: str, claude: dict, codex: dict) -> str:
    """claude, codex — {installed, signed_in, silent?}. silent — CLI не відповів: вхід невідомий, вважаємо, що він є."""
    have = {"claude": claude, "codex": codex}
    there = [p for p in PROVIDERS if have[p]["installed"]]
    if wanted in there:
        return wanted
    ready = [p for p in there if have[p]["signed_in"] or have[p].get("silent")]
    return (ready or there or ["claude"])[0]


def installed(reg, provider: str) -> bool:
    return bool(reg.codex is not None and reg.codex.exe()) if provider == "codex" else bool(reg.exe())


def gone(reg, provider: str, wait: float = 3.0, sleep=time.sleep) -> bool:
    """Чи справді агента прибрали. Під час власного оновлення CLI на мить зникає — через це розмову не міняємо."""
    end = time.monotonic() + wait
    while not installed(reg, provider):
        if time.monotonic() >= end:
            return True
        sleep(0.5)
        if provider == "codex" and reg.codex is not None:
            reg.codex.forget()
    return False


def passed(reg, chat) -> bool:
    """Чи людина вибрала іншого агента, ніж у цієї розмови."""
    choice = getattr(reg, "choice", None)
    wanted = choice.wanted() if choice is not None else ""
    return bool(wanted and wanted != chat.PROVIDER and installed(reg, wanted))


def holder(reg, chats, wait: float = 3.0):
    """Розмова, яка далі відповідає (chats — від найновішої), або None — потрібна нова. Чекаємо на агента, що зник, лише коли іншої розмови немає."""
    fit = [c for c in chats if not passed(reg, c)]
    return next((c for c in fit if installed(reg, c.PROVIDER)), None) or (fit[0] if fit and not gone(reg, fit[0].PROVIDER, wait) else None)


class Choice:
    """reg — розмови (chats.ChatRegistry); login — стан входу в Claude Code (Onboarding._login), довго не думає: має кеш."""

    def __init__(self, config, reg, login=None, mono=time.monotonic):
        self.config, self.reg, self._login, self._mono = config, reg, login, mono
        self._last, self._at, self._busy = "", -1e9, False

    def wanted(self) -> str:
        v = self.config.get(KEY)
        return v if v in PROVIDERS else ""

    def set(self, value) -> str:
        if value not in ("", *PROVIDERS):
            raise ChatError("Невідомий провайдер.")
        if value and not installed(self.reg, value):
            raise ChatError(f"{setup_agent.NAMES[value]} не знайдено на цьому комп'ютері.")
        self.config.set(KEY, value)
        return value

    def _fast(self) -> str:
        """Відповідь, для якої не треба питати про вхід; порожньо — треба."""
        there, wanted = [p for p in PROVIDERS if installed(self.reg, p)], self.wanted()
        return wanted if wanted in there else "" if len(there) == 2 else (there or ["claude"])[0]

    def now(self, model: str = "") -> str:
        """Для нової розмови: може зачекати на CLI. Названа модель сама каже, чия вона."""
        if model in MODELS:
            return "claude"
        return self._fast() or self._settle()

    def _settle(self) -> str:
        login = self._login() if self._login is not None else {"signed_in": True}
        ok = bool(login.get("signed_in"))
        # Про вхід у Codex питаємо лише тоді, коли від цього щось залежить: відповідь може забрати кілька секунд.
        ready = bool(not ok and not login.get("silent") and self.reg.codex.signed_in())
        self._last, self._at = pick("", {"installed": True, "signed_in": ok, "silent": login.get("silent")}, {"installed": True, "signed_in": ready}), self._mono()
        return self._last

    def shown(self) -> str:
        """Для сторінки: те, що відомо зараз; застаріле звіряється у фоні."""
        fast = self._fast()
        if fast:
            return fast
        if self._mono() - self._at > AGAIN and not self._busy:
            self._busy = True

            def run():
                try:
                    self._settle()
                finally:
                    self._busy = False
            threading.Thread(target=run, daemon=True, name="agent-choice").start()
        return self._last or "claude"

    def describe(self) -> dict:
        return {"wanted": self.wanted(), "now": self.shown(), "installed": [p for p in PROVIDERS if installed(self.reg, p)]}
