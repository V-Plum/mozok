"""Вигаданий агент для демо-режиму (AH-284): заступник Claude Code, що говорить тим самим потоком JSON.

Ядро запускає його замість `claude -p --input-format stream-json …` (див. demo.py): читає повідомлення зі stdin,
відповідає заздалегідь написаними ходами — думка, інструменти, запит дозволу, питання, відповідь. Моделі тут немає,
мережі, крім самого демо-ядра, теж; файлів агент не міняє: «правка» існує лише у стрічці.

Хід обирається за словами повідомлення: «котел»/«boiler», «автоматизац»/«automation», «опалення»/«heating»; інакше — коротка відповідь.
"""
from __future__ import annotations
import json
import os
import queue
import sys
import threading
import time
import urllib.request

EN = os.environ.get("MOZOK_DEMO_LANG") == "en"
PACE = float(os.environ.get("MOZOK_DEMO_PACE") or 0.35)      # с між кроками; у тестах 0
MODEL = "demo-agent"


def t(uk: str, en: str) -> str:
    return en if EN else uk


class Stopped(Exception):
    pass


class Agent:
    def __init__(self, bridge: dict, out=None):
        self.bridge, self.out = bridge, out or sys.stdout
        self.halt = threading.Event()
        self.n = 0
        self.waiting = 0                  # ходів у черзі й у роботі
        self.used = 18_000
        self._lock = threading.Lock()

    # ---- потік ----
    def send(self, **o) -> None:
        with self._lock:
            self.out.write(json.dumps(o, ensure_ascii=False) + "\n")
            self.out.flush()

    def rest(self, k: float = 1) -> None:
        if self.halt.wait(PACE * k) or self.halt.is_set():
            raise Stopped

    def said(self, *content) -> None:
        self.used += 700
        self.send(type="assistant", message={"content": list(content), "usage": {"input_tokens": self.used}})

    def think(self, tokens: int) -> None:
        self.send(type="stream_event", event={"type": "content_block_start", "content_block": {"type": "thinking"}})
        self.rest(2)
        self.send(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "thinking_delta", "estimated_tokens": tokens}})
        self.said({"type": "thinking", "thinking": ""})

    def say(self, text: str) -> None:
        for k in range(0, len(text), 60):
            self.send(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text[k:k + 60]}})
            self.rest(0.2)
        self.said({"type": "text", "text": text})

    def tool(self, name: str, data: dict, result: str = "", ask: bool = False) -> dict | None:
        """Виклик інструмента. ask — спершу дозвіл людини через ядро, як у справжнього CLI. Повертає дані дозволу або None."""
        self.n += 1
        tid = f"demo_{os.getpid()}_{self.n}"
        self.said({"type": "tool_use", "id": tid, "name": name, "input": data})
        ans = {"allow": True}
        if ask:
            ans = self.permission(name, data, tid)
            if self.halt.is_set():
                raise Stopped
        else:
            self.rest(2)
        ok = bool(ans.get("allow"))
        self.send(type="user", message={"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": not ok,
                                                     "content": result if ok else str(ans.get("message") or t("Відмовлено.", "Denied."))}]})
        self.rest()
        return ans if ok else None

    def permission(self, name: str, data: dict, tid: str) -> dict:
        b = self.bridge
        req = urllib.request.Request(f"{b['MOZOK_CORE']}/api/v1/chats/{b['MOZOK_CHAT']}/permission", method="POST",
                                     data=json.dumps({"tool": name, "input": data, "tool_id": tid}).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "X-Mozok-Chat-Key": b["MOZOK_CHAT_KEY"]})
        try:
            with urllib.request.urlopen(req, timeout=3700) as f:
                got = json.load(f)
        except (OSError, ValueError) as e:
            return {"allow": False, "message": type(e).__name__}
        return got if isinstance(got, dict) else {"allow": False}

    # ---- ходи ----
    def boiler(self) -> None:
        self.think(420)
        self.tool("Read", {"file_path": "notes/boiler.md"}, "# Boiler\n\nService every autumn. Pressure 1.5 bar.")
        self.tool("mcp__mozok__ha_history", {"entity_id": "sensor.boiler_pressure", "hours": 72}, "1.5, 1.5, 1.4, 1.4, 1.3, 1.3, 1.2")
        self.say(t("Тиск у котлі за три доби повільно впав із **1,5** до **1,2 бар**. Це ще робоча межа, але тенденція стала.\n\n"
                   "- різких стрибків немає, тож розрив труби малоймовірний;\n- найчастіша причина — підтікання на клапані або повітря в радіаторах;\n"
                   "- у нотатках сказано тримати 1,5 бар.\n\nРаджу долити воду до 1,5 бар і подивитись, чи впаде тиск знову за добу. Нагадати вам завтра?",
                   "Boiler pressure has slowly dropped from **1.5** to **1.2 bar** over three days. Still within limits, but the trend is steady.\n\n"
                   "- there are no sudden jumps, so a burst pipe is unlikely;\n- the usual cause is a weeping valve or air in the radiators;\n"
                   "- your notes say to keep it at 1.5 bar.\n\nTop it up to 1.5 bar and see whether it drops again within a day. Shall I remind you tomorrow?"))

    def automation(self) -> None:
        self.think(260)
        self.tool("Grep", {"pattern": "sunset", "path": "automations.yaml"}, "automations.yaml:4:      event: sunset")
        self.say(t("Світло вмикається рівно на заході сонця. Додам зсув на 20 хвилин раніше.",
                   "The lights come on exactly at sunset. I will move that 20 minutes earlier."))
        done = self.tool("Edit", {"file_path": "automations.yaml", "old_string": "      event: sunset\n",
                                  "new_string": "      event: sunset\n      offset: \"-00:20:00\"\n"}, t("Файл оновлено.", "The file has been updated."), ask=True)
        self.say(t("Готово: вечірнє світло вмикатиметься за 20 хвилин до заходу сонця.", "Done: the evening lights will come on 20 minutes before sunset.") if done
                 else t("Гаразд, нічого не міняю.", "All right, I am not changing anything."))

    def heating(self) -> None:
        self.think(180)
        qs = [{"header": t("Опалення", "Heating"), "question": t("Яку температуру тримати вночі у спальні?", "What should the bedroom be at night?"), "multiSelect": False,
               "options": [{"label": "18 °C", "description": t("Ощадніше", "Saves more")}, {"label": "19 °C", "description": t("Як зараз", "As it is now")},
                           {"label": "20 °C", "description": t("Тепліше", "Warmer")}]}]
        got = self.tool("AskUserQuestion", {"questions": qs}, t("Відповідь отримано.", "Answer received."), ask=True)
        self.say(t("Зрозуміло. Записав побажання, розклад лишається той самий.", "Got it. I noted the preference; the schedule stays as it is.") if got
                 else t("Гаразд, повернемось до цього пізніше.", "All right, we can come back to this later."))

    def plain(self) -> None:
        self.think(90)
        self.say(t("Це демо-режим: замість Claude Code тут вигаданий агент із кількома готовими відповідями. Спитайте його про **котел**, **автоматизації** чи **опалення**.",
                   "This is the demo: a made-up agent with a few prepared answers stands in for Claude Code. Ask it about the **boiler**, **automations** or **heating**."))

    def turn(self, text: str) -> None:
        low, began = text.lower(), time.time()
        self.send(type="system", subtype="init", model=MODEL, permissionMode="default", claude_code_version="demo", slash_commands=["compact", "context"], mcp_servers=[{"name": "mozok", "status": "connected"}])
        self.send(type="system", subtype="status", status="requesting")
        try:
            (self.boiler if "котел" in low or "котл" in low or "boiler" in low else self.automation if "автоматизац" in low or "automation" in low
             else self.heating if "опаленн" in low or "heating" in low else self.plain)()
        except Stopped:
            self.halt.clear()             # зупинено цей хід; наступний із черги піде як звичайно
        self.send(type="result", subtype="success", is_error=False, duration_ms=round((time.time() - began) * 1000), num_turns=1, usage={"output_tokens": 240},
                  modelUsage={MODEL: {"contextWindow": 200_000}})


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(str(c.get("text") or "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def main(argv: list[str]) -> int:
    for s in (sys.stdin, sys.stdout):
        s.reconfigure(encoding="utf-8")
    with open(argv[argv.index("--mcp-config") + 1], encoding="utf-8") as f:
        bridge = json.load(f)["mcpServers"]["mozok_ask"]["env"]
    agent, todo = Agent(bridge), queue.Queue()

    def work():
        while True:
            m = todo.get()
            if m is None:
                return
            agent.send(**dict(m, isReplay=True))              # «повідомлення взято» — як --replay-user-messages
            agent.turn(text_of((m.get("message") or {}).get("content")))
            agent.waiting -= 1
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if m.get("type") == "user":
            if not agent.waiting:
                agent.halt.clear()        # зупинка, що прийшла без ходу, нового не стосується
            agent.waiting += 1
            todo.put(m)
        elif m.get("type") == "control_request":
            agent.halt.set()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
