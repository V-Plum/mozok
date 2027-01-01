"""Запуск доручень: черга, пропущений час, завислий хід, місця для розмов і сама розмова запуску."""
from __future__ import annotations
import threading
import time

from . import agent_roles, errand_agent, errand_telegram, own_roles
from .agents import AgentError
from .chats import MAX_CHATS
from .jobs import _next_run
from .errand_form import ERRAND_BUDGET, ErrandError
from .errand_allow import _task

KEEP_CHATS = 3                 # стільки розмов одного доручення живе водночас; прочитані старі закриваються
LATE_OK = 6 * 3600             # запуск, спізнілий більше, пропускається до наступного разу
MAX_RUNNING = 2                # стільки доручень працює водночас
MAX_ERRAND_CHATS = MAX_CHATS - 4     # решта місць розмов — власникові
START_GRACE = 180              # с після старту ядра без запусків
WAIT_EXTRA = 3600              # с понад бюджет часу: запуск, що висить довше (чекає власника чи завис), зупиняється
STALE = "Доручення зупинено: запуск тривав надто довго ({m} хв) — чекав на відповідь або завис. Запустіть його ще раз, коли будете поруч."
STOPPED = "Хід перервано перезапуском Mozok: доручення не закінчило роботу. Запустіть його ще раз або дочекайтесь наступного разу."
BY = "доручення"                # так підписано повідомлення, яке надсилає саме доручення
ROLE_LOST = "Роль цього доручення невідома цій версії Mozok. Відкрийте доручення й виберіть роль."


class Runs:
    """Частина Errands: розклад, запуск і розмови, які від нього лишились."""

    def _chats(self, r: dict) -> list:
        """Розмови цього доручення, які ще існують (старіші спершу)."""
        reg = self.facade.chats
        got = [reg.chats.get(c) for c in r.get("chats") or []] if reg is not None else []
        return [c for c in got if c is not None]

    def _all_chats(self) -> list:
        return [c for r in self._items for c in self._chats(r)]

    @staticmethod
    def _owner_spoke(chat) -> bool:
        """Власник продовжив розмову сам: така розмова вже його, а не доручення. Позначка лишається в розмові назавжди."""
        if chat.meta.get("owner_spoke"):
            return True
        if any(e.get("kind") == "user" and not str(e.get("by") or "").startswith(BY) for e in list(chat.events)):
            chat.meta["owner_spoke"] = True
            return True
        return False

    def _detach(self) -> bool:
        """Розмови, де власник писав сам, відв'язати від доручень (викликати під замком). Вони більше не «запуск»."""
        changed = False
        for r in self._items:
            for c in self._chats(r):
                if self._owner_spoke(c):
                    c.meta.pop("errand", None)
                    r["chats"] = [x for x in r["chats"] if x != c.meta["id"]]
                    changed = True
        return changed

    # ---- розклад ----
    def _running(self) -> int:
        return len(self._starting | {r["id"] for r in self._items if any(c.busy for c in self._chats(r))})

    def _blocked(self, r: dict, claim: bool = False) -> str:
        """Чому доручення зараз не можна запускати (викликати під замком); порожньо — можна, і тоді воно зайняте за нами."""
        if r["id"] in self._starting or any(c.busy for c in self._chats(r)):
            return "попередній запуск ще працює"
        if self._running() >= MAX_RUNNING:
            return f"уже працює {MAX_RUNNING} доручення — це чекає своєї черги"
        if claim:
            self._starting.add(r["id"])
        return ""

    def _recover_once(self) -> None:
        """Після перезапуску ядра: запуск, який він обірвав, не має зникнути мовчки — його розмова отримує запис про це."""
        with self._lock:
            if self._recovered:
                return
            self._recovered = True
            cut = []
            for r in self._items:
                for c in self._chats(r):
                    if c.busy or c.alive() or self._owner_spoke(c):
                        continue
                    kinds = [e.get("kind") for e in list(c.events)]
                    if "user" not in kinds:
                        continue
                    after = kinds[len(kinds) - kinds[::-1].index("user"):]
                    if not any(k in ("result", "error", "note", "dropped") for k in after):     # хід не мав жодного кінця
                        cut.append(c)
        for c in cut:
            try:
                c.emit("error", text=STOPPED)
            except Exception as e:             # noqa: BLE001
                self.log.warning("доручення: відновлення після перезапуску: %r", e)

    def _stale(self, now: float) -> list:
        """Запуски, що висять довше за бюджет часу з запасом (викликати під замком): чекають власника годинами або зависли."""
        out = []
        for r in self._items:
            last = r.get("last") or {}
            cap = ((r.get("budget") or {}).get("minutes") or ERRAND_BUDGET["minutes"]) * 60 + WAIT_EXTRA
            for c in self._chats(r):
                if c.busy and c.meta["id"] == last.get("chat") and last.get("ok") is True and now - last.get("at", now) > cap:
                    out.append((c, round(cap / 60)))
        return out

    def tick(self) -> int:
        """Запустити доручення, яким час. Викликає двигун завдань; повертає, скільки запущено."""
        if self._frozen:
            return 0
        self._recover_once()
        now = self._now()
        if self._mono() - self._born < START_GRACE:
            return 0
        hold = getattr(self.facade, "lifecycle", None)
        held = bool(hold and hold.held())
        due = []
        with self._lock:
            dirty = self._detach()
            stale = self._stale(now)
        for c, minutes in stale:               # поза замком: зупинка розмови — це процес і запис на диск
            try:
                c.stop()
                c.emit("error", text=STALE.format(m=minutes))
            except Exception as e:             # noqa: BLE001
                self.log.warning("доручення: зупинка завислого запуску: %r", e)
        with self._lock:
            for r in self._items:
                if r.get("paused"):
                    continue
                nxt = r.get("next")
                if not isinstance(nxt, (int, float)) or nxt - now > 8 * 86400:     # немає або годинник перевели назад
                    r["next"], dirty = _next_run(r, now), True
                    continue
                if now < nxt:
                    continue
                if held:
                    r["next"], dirty = _next_run(r, now), True
                    r.pop("queued", None)
                    r["last"] = {"at": round(now), "ok": None, "note": errand_telegram.HELD}
                elif now - nxt > LATE_OK:
                    r["next"], dirty = _next_run(r, now), True
                    note = "пропущено: не дочекалось своєї черги" if r.pop("queued", None) else "пропущено: у час запуску Mozok не працював"
                    r["last"] = {"at": round(now), "ok": None, "note": note}
                else:
                    mine = r["id"] in self._starting or any(c.busy for c in self._chats(r))
                    if not mine and self._blocked(r):
                        r["queued"] = True         # черга: час запуску не зсуваємо, візьмемо на одному з наступних кроків
                        continue
                    r["next"], dirty = _next_run(r, now), True
                    r.pop("queued", None)
                    why = self._blocked(r, claim=True)
                    if why:
                        prev = (r.get("last") or {}).get("chat")       # розмова запуску, що ще триває, лишається в записі
                        r["last"] = {"at": round(now), "ok": None, "note": "пропущено: " + why, **({"chat": prev} if prev else {})}
                    else:
                        due.append(r)
            if dirty:
                self._save_quiet()
        started = 0
        for r in due:                          # окремим потоком: знімок і запуск CLI не затримують завдання ядра
            try:
                threading.Thread(target=self._run_quiet, args=(r,), daemon=True, name=f"errand-{r['id']}").start()
                started += 1
            except Exception as e:             # noqa: BLE001 — потік не стартував: доручення не має лишитись «зайнятим»
                with self._lock:
                    self._starting.discard(r["id"])
                self.log.warning("доручення %s: потік не запущено: %r", r.get("id"), e)
        return started

    def _run_quiet(self, r: dict) -> None:
        try:
            self._run(r, "розклад")
        except ErrandError:
            pass
        except Exception as e:                 # noqa: BLE001 — одне доручення не має зупинити решту
            self.log.warning("доручення %s: %r", r.get("id"), e)

    def _make_room(self, r: dict) -> str:
        """Звільнити місце перед запуском і зайняти його (`_reserved`); повертає причину, чому запускати не можна, або порожньо."""
        reg = self.facade.chats
        with self._lock:
            self._detach()
            live = self._chats(r)
            board = getattr(self.facade, "board", None)
            spare = []                             # прочитані й без запитів — можна закрити; непрочитані лишаються власникові
            for c in live:
                pub = c.public()
                if not c.busy and not pub.get("unread") and not pub.get("waiting") and not (board is not None and board.asks(c.meta["id"])):
                    spare.append(c)
            close = spare[:max(0, len(live) - KEEP_CHATS + 1)]
            if len(live) - len(close) >= KEEP_CHATS:
                return f"{KEEP_CHATS} попередні підсумки ще не прочитано — нового запуску немає"
            if (len(self._all_chats()) - len(close) + self._reserved >= MAX_ERRAND_CHATS
                    or len(reg.chats) - len(close) + self._reserved >= MAX_CHATS):
                return "забагато відкритих розмов — прочитайте й закрийте старі підсумки"
            self._reserved += 1
        for c in close:                            # тепер, коли запуск точно буде; власник міг написати щойно — тоді не чіпати
            if c.busy or self._owner_spoke(c):
                continue
            try:
                reg.close(c.meta["id"])
            except Exception as e:                 # noqa: BLE001
                self.log.warning("доручення: стару розмову не закрито: %r", e)
        return ""

    def _run(self, r: dict, by: str, manual: bool = False) -> dict:
        """Запуск доручення, яке вже зайняте за нами в `_starting` (див. `_blocked`)."""
        reg = self.facade.chats
        eid = r["id"]
        note, ok, chat, reserved = "", True, None, False
        try:
            with self._lock:                   # поки чекали потоку, доручення могли видалити чи поставити на паузу
                gone = r not in self._items or (not manual and r.get("paused"))
            if gone:
                return {"chat": None, "note": ""}
            try:
                role = agent_roles.role_of(r)
                if not agent_roles.known(role):
                    raise ErrandError(own_roles.LOST if own_roles.lost(r) else ROLE_LOST)
                note = self._make_room(r)
                if note:
                    ok = None
                else:
                    reserved = True
                    used = errand_agent.still(r, reg)
                    chat = reg.create(f"{r['title']} · {time.strftime('%d.%m %H:%M', time.localtime(self._now()))}"[:60], r.get("cwd") or "",
                                      *used, "manual", r.get("budget"), True, provider=r.get("provider") or "claude", **({"role": role} if role else {}))
                    chat.meta["errand"], chat.meta["errand_task"] = eid, _task(r)
                    with self._lock:           # розмову записано до першого повідомлення: перезапуск посередині її не загубить
                        if r in self._items:
                            # Сталі дозволи (AH-295) — під тим самим замком, що й запис розмови: щойно знятий сюди не потрапить.
                            self._verify()             # сховище мовчало на старті: чужий дозвіл не має встигнути в запуск
                            if self.policy() == "errand" and r.get("allow"):
                                chat.meta["allow"] = list(r["allow"])
                            r["chats"] = [c.meta["id"] for c in self._chats(r)] + [chat.meta["id"]]
                            self._save_quiet()
                        self._reserved -= 1
                        reserved = False
                    reg.save()
                    if errand_agent.told(r, used):
                        chat.emit("note", text=errand_agent.told(r, used))
                    chat.send(r["prompt"], f"{BY} «{r['title']}»")
            except Exception as e:             # noqa: BLE001 — розклад не має впасти через одне доручення
                note, ok = (str(e) if isinstance(e, AgentError) else repr(e)[:200]), False
                if not isinstance(e, AgentError):
                    self.log.warning("доручення %s: %r", eid, e)
                if chat is not None and not chat.busy:      # розмова створилась, але повідомлення не пішло: порожню не лишаємо
                    try:
                        reg.close(chat.meta["id"])
                    except Exception:          # noqa: BLE001
                        pass
                    chat = None
            with self._lock:
                if r in self._items:
                    if chat or not manual:     # відмова на ручний запуск не затирає запис про справжній останній запуск
                        r["last"] = {"at": round(self._now()), "ok": ok, "note": note, **({"chat": chat.meta["id"]} if chat else {})}
                    r["chats"] = [c.meta["id"] for c in self._chats(r)]
                    self._save_quiet()
        finally:
            with self._lock:
                self._starting.discard(eid)
                if reserved:
                    self._reserved -= 1
        if chat or ok is False:
            try:
                self.facade.journal.add(by, "errand.run", ok is not False, f"Доручення «{r['title']}»: " + ("розмову відкрито" if chat else note))
            except Exception as e:             # noqa: BLE001
                self.log.warning("доручення %s: журнал: %r", eid, e)
        if chat is None and (manual or ok is False):
            raise ErrandError(note[0].upper() + note[1:] + ("" if note.endswith(".") else "."))
        return {"chat": chat.meta["id"] if chat else None, "note": note}
