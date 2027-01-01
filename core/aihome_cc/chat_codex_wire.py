"""Запити Mozok до Codex і доставка повідомлень (AH-237): у хід, що триває, або новим ходом."""
from __future__ import annotations
import time

from .chats import ChatError

REPLY = 30.0


class Silent(ChatError):
    """Codex не відповів вчасно: чи взяв він запит, невідомо — повторювати наосліп не можна."""


class CodexWire:
    """Частина CodexChat: запит і відповідь за номером, повідомлення людини, зупинка ходу."""

    # ---- запити до Codex ----
    def _post(self, proc, method: str, params: dict, then=None, loose: bool = True) -> int:
        """loose — відповіді ніхто не чекає: запис про запит прибере читач потоку."""
        n = next(self._ids)
        with self.lock:
            self._calls[n] = {"done": False, "then": then, "loose": loose}
        try:
            self._write(proc, {"method": method, "id": n, "params": params})
        except BaseException:
            with self.lock:
                self._calls.pop(n, None)
            raise
        return n

    def _call(self, proc, method: str, params: dict, timeout: float = REPLY, then=None):
        """Запит із відповіддю; then(result) виконує читач потоку, у порядку подій. Не з потоку читача."""
        if proc is None:
            raise ChatError("Codex зупинено.")
        n = self._post(proc, method, params, then, loose=False)
        end = time.monotonic() + timeout
        with self.lock:
            c = self._calls[n]
            while not c["done"] and time.monotonic() < end and proc.poll() is None:
                self.lock.wait(timeout=0.2)
            self._calls.pop(n, None)
        if not c["done"]:
            tail = " ".join(getattr(self, "_stderr", []))[-300:] if proc.poll() is not None else ""
            raise Silent(f"Codex не відповів ({method})." + (f" {tail}" if tail else ""))
        if c.get("error") is not None:
            err = c["error"]
            raise ChatError(str(err.get("message") if isinstance(err, dict) else err)[:400] or f"Codex відмовив ({method}).")
        return c.get("result")

    def _ask_halt(self, proc):
        with self.lock:
            thread, turn = self._thread, self._turn_id
        if not turn:
            raise ValueError("no turn to interrupt")        # хід ще не почався: базовий клас зупинить процес
        self._halt_subs(proc)
        self._post(proc, "turn/interrupt", {"threadId": thread, "turnId": turn})

    def _halt_subs(self, proc) -> int:
        """Перервати підагентів: хід розмови скінчився чи зупинено, а вони правили б файли далі без нагляду."""
        with self.lock:
            live, self._sub_turns = dict(self._sub_turns), {}
        for thread, turn in live.items():
            try:
                self._post(proc, "turn/interrupt", {"threadId": thread, "turnId": turn})
            except (OSError, AttributeError, ValueError):
                break
        return len(live)

    def _goes_on(self, queued: bool) -> bool:
        return bool(self._turn_id or self.owed)

    def _limits(self) -> dict:
        return (self.reg.codex.limits() if self.reg.codex is not None else None) or {}

    def _deliver(self, seq: int, said: str, blocks: list[dict], shown: list[dict]):
        rows = ([{"type": "text", "text": self._role_said(said), "text_elements": []}] if said else []) \
            + [{"type": "localImage", "path": f["path"]} for f in shown if f.get("image")]
        with self.lock:
            self._said[seq] = {"input": rows, "turn": None, "opened": False}      # turn — кому віддано; opened — ним хід і почався
        try:
            self._hand(seq)
        except BaseException:
            with self.lock:
                self._said.pop(seq, None)
            raise

    def _hand(self, seq: int):
        """Віддати повідомлення: у хід, що триває, або новим ходом. По одному — тоді відомо, який хід почався."""
        with self._hand_lock:
            proc = self.proc
            with self.lock:
                row, turn, thread = self._said.get(seq), self._turn_id, self._thread
                if row is None or (row["turn"] and row["turn"] not in self._gone):      # уже взято або вже віддано ходові, що триває
                    return
                row["turn"] = None
            base = {"threadId": thread, "clientUserMessageId": str(seq), "input": row["input"]}

            def steered(r):
                row["turn"] = str((r or {}).get("turnId") or turn)

            def begun(r):
                row["opened"] = True
                row["turn"] = str(((r or {}).get("turn") or {}).get("id") or "")
                self._begin(row["turn"])
            if turn:
                try:
                    self._call(proc, "turn/steer", {**base, "expectedTurnId": turn}, then=steered)
                    with self.lock:
                        if row["turn"] not in self._gone or self._said.get(seq) is not row:
                            return
                        row["turn"] = None       # відповідь спізнилась: того ходу вже немає, а повідомлення лишилось невзятим
                except Silent:                   # чи взяв — скаже подія; не скаже до кінця ходу — поїде наступним
                    if proc.poll() is not None:  # не мовчить, а помер
                        raise
                    with self.lock:
                        row["turn"] = row["turn"] or turn
                        if row["turn"] not in self._gone or self._said.get(seq) is not row:
                            return
                        row["turn"] = None       # хід скінчився, поки ми чекали: про це повідомлення він уже не згадає
                except ChatError:                # хід саме скінчився — починаємо новий; процес помер — скаже наступний запит
                    if proc is None or proc.poll() is not None:
                        raise
            effort = self.meta.get("effort")
            try:
                self._call(proc, "turn/start", {**base, **({"effort": effort} if effort else {})}, then=begun)
            except Silent:                       # людині скажемо «не прийняв», тож і початись потім хід не має
                self.stop()
                raise
            with self.lock:                      # хід скінчився раніше, ніж прийшла відповідь про його початок: чекати нічого
                if row["turn"] in self._gone and self._said.get(seq) is row:
                    self._forget([seq])

    def _forget(self, seqs: list[int]) -> None:
        """Повідомлень більше не чекаємо; нічого не лишилось — розмова вільна. Під замком."""
        self.owed = [o for o in self.owed if o[0] not in seqs]
        for s in seqs:
            self._said.pop(s, None)
        if not self.owed and not self._turn_id:
            self.busy, self.phase = False, {}
            self.rev += 1
            self.lock.notify_all()

    def _again(self, turn: str):
        """Повідомлення, що прийшли під кінець ходу й лишились невзятими, — наступним ходом."""
        with self.lock:
            left = [s for s, _q in self.owed if (self._said.get(s) or {}).get("turn") == turn]
        for seq in left:
            try:
                self._hand(seq)
            except (OSError, AttributeError, ValueError, ChatError) as e:
                self.reg.log.info("розмова %s: чергу не передано: %s", self.meta["id"], e)
                with self.lock:
                    self._forget([seq])
                self.emit("dropped", of=[seq])
