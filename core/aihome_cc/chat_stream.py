"""Розбір потоку подій Claude Code у стрічку розмови."""
from __future__ import annotations
import threading

from . import agent_guard
from .chat_base import ERRAND_SERVERS, TEXT_CAP, _count, brief, limit_info, result_text


class ChatStream:
    """Частина Chat: потік CLI."""

    def handle(self, m: dict):
        kind, sub = m.get("type"), m.get("subtype")
        if kind == "system" and sub == "init":
            if not self.meta.get("started"):
                self.meta["started"] = True
                self.reg.save()
            with self.lock:
                self.info.update(model=m.get("model"), mode=m.get("permissionMode"), version=m.get("claude_code_version"),
                                 commands=sorted(set(m.get("slash_commands") or []))[:400],
                                 mcp=[{"name": s.get("name"), "status": s.get("status")} for s in m.get("mcp_servers") or []])
            extra = sorted({str(s.get("name")) for s in m.get("mcp_servers") or [] if isinstance(s, dict)} - ERRAND_SERVERS) if self.errand_run else []
            if extra:                     # плагін чи налаштування підсунули ще один сервер: доручення з ним не працює
                self.emit("error", text="Доручення зупинено: Claude Code підключив сторонні сервери MCP ({}), а доручення працює лише з інструментами Mozok.".format(", ".join(extra)[:300]))
                threading.Thread(target=self.stop, daemon=True).start()
            self.touch()
        elif kind == "stream_event":
            ev = m.get("event") or {}
            if m.get("parent_tool_use_id"):
                return
            et, delta = ev.get("type"), ev.get("delta") or {}
            if et == "content_block_delta" and delta.get("type") == "text_delta":
                with self.lock:
                    if self.phase.get("what") == "compacting":     # переказ розмови, який CLI пише сам собі, — не відповідь агента
                        return
                    self.partial += delta.get("text", "")
                    if self.phase.get("what") != "writing":
                        self.phase = {"what": "writing", "since": round(self.reg.now(), 1)}
                    self.rev += 1
                    self.lock.notify_all()
            elif et == "content_block_start" and (ev.get("content_block") or {}).get("type") == "thinking":
                self._phase("thinking")
            elif et == "content_block_delta" and delta.get("type") == "thinking_delta" and delta.get("estimated_tokens"):
                self._phase("thinking", tokens=delta["estimated_tokens"])
        elif kind == "system" and sub == "status":
            if m.get("status") == "compacting" and self.busy:      # CLI стискає розмову: це може тривати з хвилину
                self._phase("compacting")
            elif self.busy and (m.get("status") == "requesting" or self.phase.get("what") == "compacting"):
                self._phase("waiting")                             # і коли стиснення скінчилось чи не вдалось (status: null)
        elif kind == "system" and sub == "compact_boundary":
            # Розмова стиснулась (AH-227): далі агент пам'ятає раніше сказане лише в переказі — власник має це бачити в стрічці.
            cm = m.get("compact_metadata") if isinstance(m.get("compact_metadata"), dict) else {}
            pre = _count(cm.get("pre_tokens"), 1, 100_000_000)
            with self.lock:
                self.info.pop("context_tokens", None)             # скільки зайнято тепер, скаже наступна відповідь
                self.meta.pop("context_tokens", None)
                ended = self.busy and self.phase.get("what") == "compacting"
            if ended:                                             # не кожна версія CLI каже «requesting» після стиснення
                self._phase("waiting")
            self.emit("compact", **({"tokens": pre} if pre else {}), **({"manual": True} if cm.get("trigger") == "manual" else {}))
        elif kind == "assistant":
            parent = m.get("parent_tool_use_id")
            msg = m.get("message") or {}
            for c in msg.get("content") or []:
                if c.get("type") == "text" and c.get("text", "").strip():
                    if not parent:
                        with self.lock:
                            self.partial = ""
                    self.emit("text", text=c["text"], **({"parent": parent} if parent else {}))
                elif c.get("type") == "tool_use":
                    self.emit("tool", tool_id=c.get("id"), name=c.get("name"), input=brief(c.get("input")),
                              **self._diff(c.get("name"), c.get("input")), **({"parent": parent} if parent else {}))
                    if not parent:
                        self._phase("tool", name=c.get("name"))
                    with self.lock:           # крок субагента — теж крок: делегуванням межу не обійти
                        self.steps += 1
                    self.check_budget()
                elif c.get("type") == "thinking" and not parent:
                    # Тексту роздумів CLI зазвичай не віддає — лише факт і тривалість; є текст — покажемо і його.
                    with self.lock:
                        ph = dict(self.phase) if self.phase.get("what") == "thinking" else {}
                    said = str(c.get("thinking") or "").strip()
                    self.emit("thought", ms=round((self.reg.now() - ph["since"]) * 1000) if ph else None,
                              **({"tokens": ph["tokens"]} if ph.get("tokens") else {}),
                              **({"text": said[:TEXT_CAP]} if said else {}))
            u = msg.get("usage") or {}
            if u and not parent:
                with self.lock:           # скільки контексту зайнято зараз: усе, що пішло на вхід останнього запиту
                    self.info["context_tokens"] = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                                   + u.get("cache_creation_input_tokens", 0))
        elif kind == "user" and m.get("isReplay"):
            # CLI підтверджує: це повідомлення він узяв у роботу (одразу або після поточного кроку).
            if m.get("isSynthetic"):      # не слова власника (переказ після стиснення): нічиє повідомлення цим не «взято»
                return
            content = (m.get("message") or {}).get("content")
            if isinstance(content, list) and any(c.get("type") == "tool_result" for c in content):
                return
            with self.lock:
                self.replays = True
                seq, queued = self.owed.pop(0) if self.owed else (0, False)
            if queued:
                self.emit("taken", of=seq)
        elif kind == "user":
            content = (m.get("message") or {}).get("content")
            for c in content if isinstance(content, list) else []:
                if c.get("type") == "tool_result":
                    if not m.get("parent_tool_use_id") and self.busy:
                        self._phase("waiting")
                    text = result_text(c.get("content"))
                    if c.get("is_error") and self.errand_run and agent_guard.ERRAND_MARK in text:
                        # відмовив хук доручення (до запиту дозволу справа не дійшла): власник має це побачити
                        self.emit("note", text="Mozok не виконав виклик доручення. Причина — у відповіді інструмента нижче.")
                    self.emit("tool_result", tool_id=c.get("tool_use_id"), ok=not c.get("is_error"),
                              text=text[:TEXT_CAP], more=max(0, len(text) - TEXT_CAP),
                              **({"parent": m["parent_tool_use_id"]} if m.get("parent_tool_use_id") else {}))
        elif kind == "rate_limit_event":
            lim = limit_info(m.get("rate_limit_info"))
            if lim:
                with self.lock:
                    self.info["rate_limit"], self.info["rate_limit_at"] = lim, self.reg.now()
                self.reg.rate_limit = lim
                self.touch()
        elif kind == "result":
            usage = m.get("usage") or {}
            for mu in (m.get("modelUsage") if isinstance(m.get("modelUsage"), dict) else {}).values():
                win = _count(mu.get("contextWindow"), 1000, 10_000_000) if isinstance(mu, dict) else None
                if win is not None:
                    with self.lock:
                        self.info["context_window"] = win
            self._finish(not m.get("is_error"), str(m.get("result")) if m.get("is_error") and m.get("result") else "", subtype=sub,
                         ms=m.get("duration_ms"), turns=m.get("num_turns"), out_tokens=usage.get("output_tokens"), cost=m.get("total_cost_usd"))

    def _finish(self, fine: bool, text: str = "", **numbers):
        """Хід скінчився: підсумок у стрічку, лічильники ходу — на нуль. text — чому не вийшло."""
        with self.lock:
            # Повідомлення, надіслане під кінець ходу, CLI візьме наступним ходом — тоді розмова ще не вільна.
            # Без підтверджень (старий CLI) лічити нічого: вважаємо хід завершеним.
            if not self.replays:
                self.owed = []
            self.busy, self.partial, self.phase = bool(self.owed), "", {}
            halted, self.halting = self.halting is not None, None
            over, self.over, self.steps, self.waited = self.over, None, 0, 0.0
            self.turn += 1
            if self.busy:
                self.turn_since = round(self.reg.now(), 1)
            win = _count(self.info.get("context_window"), 1000, 10_000_000)
            if win is not None:
                self.meta["context_window"] = win            # і після перезапуску ядра
            now_used = _count(self.info.get("context_tokens"), 1, 10_000_000)
            if now_used is not None:
                self.meta["context_tokens"] = now_used
        self.emit("result", ok=halted or bool(over) or fine, **({"stopped": True} if halted or over else {}), **({"budget": over} if over else {}),
                  **numbers, **({"text": text[:TEXT_CAP]} if text and not halted and not over else {}))
        self.meta["last"] = round(self.reg.now())
        self.reg.save()
