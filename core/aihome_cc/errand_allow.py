"""Сталі дозволи доручень (AH-295): що власник дозволив «завжди», печатка на цьому переліку й коли дозвіл перестає діяти."""
from __future__ import annotations
import hashlib
import json
import os

from . import chat_rules, errand_agent
from .errand_form import ErrandError

POLICY_KEY = "agents.errand_allow"
POLICIES = ("errand", "run")       # дозвіл «завжди дозволяти», даний у розмові доручення: на всі запуски чи на один
MAX_ALLOW = 40
SEAL_ALLOW = "errand_allow"        # назва печатки (seal.py): хто, що й де має робити без запиту
ALLOW_CHANGED = ("Сталі дозволи доручень не підтверджено печаткою Mozok: жоден із них не діє, доручення знову питають про кожну команду. "
                 "Потрібні дайте заново, коли агент спитає")


def _allow_of(v) -> list[str]:
    """Перелік дозволених інструментів із файла: лише непорожні назви, без повторів."""
    return sorted({x for x in v if isinstance(x, str) and x})[:MAX_ALLOW] if isinstance(v, list) else []


def _task(r: dict) -> str:
    """Відбиток завдання й теки: дозвіл із розмови, що виконувала вже змінене завдання, до нового не потрапляє."""
    cwd = os.path.normcase(os.path.normpath(str(r.get("cwd") or "")))
    return hashlib.sha256((f"{r.get('prompt')}\n{cwd}" + (f"\n{r['role']}" if "role" in r else "") + errand_agent.mark(r)).encode("utf-8")).hexdigest()[:16]


class Allowed:
    """Частина Errands: дозволи між запусками."""

    def _allow_payload(self) -> bytes:
        """Що саме запечатано: дозвіл разом із завданням і текою, яким його дали, — підміна підказки теж рахується."""
        return json.dumps(sorted([r["id"], r.get("prompt"), r.get("cwd"), r["allow"], *([r["role"]] if "role" in r else []), *([errand_agent.mark(r)] if errand_agent.mark(r) else [])] for r in self._items if r.get("allow")),
                          ensure_ascii=False).encode("utf-8")

    def _check_seal(self) -> None:
        """Дозвіл, дописаний у файл не через Mozok, — це команди без запиту власникові: такі дозволи не діють. Версій, що
        писали б їх без печатки, не було, тож і ще не запечатаний перелік приймається лише порожнім."""
        was = self._allow_payload()
        st = self.seal.check(SEAL_ALLOW, was)
        if st in ("ok", "off"):
            self._sealed, self._unchecked = (was, None) if st == "ok" else (None, was)
            return
        if any(r.get("allow") for r in self._items):
            for r in self._items:
                r["allow"] = []
            self.notes.append(("errand.allow.unsigned", False, ALLOW_CHANGED))
            self.log.error("доручення: сталі дозволи змінено не через Mozok — жоден із них не діє")
            self._save_quiet()                 # печатка й файл разом: інакше те саме повторювалось би щозапуску
            return
        try:
            self._stamp()
        except ErrandError as e:
            self.log.warning("доручення: дозволи не запечатано (%s)", e)

    def _drop_wide(self) -> None:
        """Дозволи на весь командний рядок, дані до AH-324, уже не діють: потрібні команди власник дозволить поіменно."""
        wide = [r for r in self._items if chat_rules.narrow(r.get("allow")) != (r.get("allow") or [])]
        for r in wide:
            lost = set(r["allow"]) - set(chat_rules.narrow(r["allow"]))
            r["allow"] = chat_rules.narrow(r["allow"])
            if lost & set(chat_rules.COMMAND_TOOLS):
                self.notes.append(("errand.allow", True, f"Доручення «{r['title']}»: дозвіл на будь-яку команду більше не діє — агент спитає про кожну нову команду окремо"))
            if lost - set(chat_rules.COMMAND_TOOLS):
                self.notes.append(("errand.allow", True, f"Доручення «{r['title']}»: загальний дозвіл Codex на мережу чи ширші права більше не діє — агент спитає про кожну адресу окремо"))
        if wide and not self._frozen and self._unchecked is None:      # сховище мовчить — не писати: печатка на старті не збіглась би
            self._save_quiet()

    def _verify(self) -> bool:
        """Сховище мовчало на старті: не запечатати того, чого ніхто не перевірив. False — воно мовчить і досі."""
        if self._unchecked is None or self.seal is None:
            return True
        st = self.seal.check(SEAL_ALLOW, self._unchecked)
        if st == "off":
            return False
        if st == "ok":
            self._sealed = self._unchecked
        elif any(r.get("allow") for r in self._items):
            for r in self._items:
                r["allow"] = []
            self.log.error("доручення: сталі дозволи не підтверджено печаткою — жоден із них не діє")
            self.facade.journal.add("ядро", "errand.allow.unsigned", False, ALLOW_CHANGED)
        self._unchecked = None
        return True

    def _stamp(self) -> bytes | None:
        """Відбиток поточних дозволів — у сховище. Повертає попередній вміст, якщо він змінився (щоб повернути, коли файл
        не запишеться). Сховище зникло посеред роботи — ErrandError, і файл не пишеться."""
        if self.seal is None:
            return None
        if not self._verify():
            return None
        payload = self._allow_payload()
        if payload == self._sealed:
            return None
        before = self._sealed
        try:
            self._sealed = payload if self.seal.stamp(SEAL_ALLOW, payload) else None
        except OSError as e:
            raise ErrandError(str(e)) from e
        return before

    # ---- дозволи між запусками (AH-295) ----
    def policy(self) -> str:
        """«errand» — дозвіл, даний у розмові доручення, діє в усіх наступних запусках (типово: рішення власника
        31.12.2026 — інакше доручення за розкладом щоразу чекало б на людину); «run» — лише в тій розмові."""
        try:
            v = self.facade.config.get(POLICY_KEY)
        except Exception:                # noqa: BLE001
            v = None
        return v if v in POLICIES else "errand"

    def set_policy(self, value: str) -> str:
        if value not in POLICIES:
            raise ErrandError("Невідоме значення: дозвіл діє або в усіх запусках доручення, або в одному.")
        if value == "run":                     # «лише в цьому запуску»: раніше запам'ятане не чекає тихо, поки перемкнуть назад
            with self._lock:
                if any(r.get("allow") for r in self._items):      # нема чого скидати — збій диска не заважає обрати суворіше
                    with self._change():
                        for r in self._items:
                            r["allow"] = []
        self.facade.config.set(POLICY_KEY, value)
        return value

    def rule_changed(self, chat, tool: str, on: bool, by: str = "ui") -> None:
        """Власник у розмові доручення натиснув «Завжди дозволяти» (або зняв дозвіл): запам'ятати в самому дорученні.
        Розмова, від'єднана від доручення (власник писав у ній сам), на доручення вже не впливає."""
        eid = chat.meta.get("errand")
        if not eid or not isinstance(tool, str) or not tool or (on and self.policy() != "errand"):
            return
        with self._lock:
            r = next((x for x in self._items if x["id"] == eid), None)
            have = list(r.get("allow") or []) if r else []
            if r is None or (tool in have) == on or self._owner_spoke(chat):
                return
            title, saved, full = r["title"], False, on and len(have) >= MAX_ALLOW
            if full:
                pass
            elif not on or chat.meta.get("errand_task") == _task(r):      # інакше завдання змінили, поки розмова виконувала попереднє
                r["allow"] = sorted([*have, tool]) if on else [x for x in have if x != tool]
                saved = self._save_quiet()
                if on and not saved:
                    r["allow"] = have          # не записалось — не обіцяємо: наступний запуск спитає
        if full:
            self.facade.journal.add(by, "errand.allow", False, f"Доручення «{title}»: перелік дозволів повний ({MAX_ALLOW}), нового не додано — зніміть зайві на картці доручення")
            return
        if not on and not saved:               # знятий дозвіл уже не діє, але на диску лишився: сказати, а не мовчати
            self.facade.journal.add(by, "errand.allow", False, f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} знято, але не записано; після перезапуску Mozok перевірте його на картці доручення")
            return
        if not saved:
            self.facade.journal.add(by, "errand.allow", False, f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} не запам'ятався, наступний запуск спитає знову")
            return
        self.facade.journal.add(by, "errand.allow", True, f"Доручення «{title}»: без запиту в усіх наступних запусках дозволено {chat_rules.short(tool)}" if on
                                else f"Доручення «{title}»: дозвіл на {chat_rules.short(tool)} без запиту знято")

    def forget(self, eid: str, tool: str) -> str:
        """Зняти сталий дозвіл доручення — і з нього самого, і з його розмов, що ще живі."""
        with self._change():
            r = self._get(eid)
            if tool not in (r.get("allow") or []):
                raise ErrandError("Такого дозволу в цього доручення немає.")
            r["allow"] = [x for x in r["allow"] if x != tool]
            live, title = self._chats(r), r["title"]
        for c in live:
            try:
                c.forget(tool)
            except Exception as e:       # noqa: BLE001 — у самому дорученні дозволу вже немає: нові запуски питатимуть
                self.log.warning("доручення %s: дозвіл %s у розмові не знявся: %r", eid, tool, e)
        return title

    def role_changed(self, role: str) -> None:
        """Можливості власної ролі змінюють: сталі дозволи доручень із нею знімаються, як і тоді, коли вибирають іншу роль."""
        with self._lock:
            if any(r.get("role") == role and r.get("allow") for r in self._items):
                with self._change():
                    for r in self._items:
                        if r.get("role") == role:
                            r.pop("allow", None)
