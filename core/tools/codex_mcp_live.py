"""AH-189: жива перевірка, що Codex бачить довідники й інструменти Mozok, — справжній CLI під підпискою проти демо-ядра.

Ядро працює на вигаданому домі (demo.py) у тимчасовій теці, справжнього дому ніщо не торкається. Один короткий хід
найдешевшої моделі: прочитати довідник через mozok_guide і знайти сутність через mozok_ha_states. Запускається руками:

    python -X utf8 core/tools/codex_mcp_live.py [модель]
"""
import logging
import os
import pathlib
import shutil
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
tmp = pathlib.Path(tempfile.mkdtemp(prefix="mozok-codexmcp-"))
data, work = tmp / "data", tmp / "work"
work.mkdir()
os.environ["MOZOK_DATA"] = str(data)
sys.path[:0] = [str(HERE), str(HERE.parent)]
import demo  # noqa: E402

PORT = 8867
_, stop, _, _ = demo.start(PORT, "en", data)
from aihome_cc import chats, codex_cli, paths  # noqa: E402
from aihome_cc.config import Config  # noqa: E402
from aihome_cc.skills import AgentKit  # noqa: E402

bad, c = [], None


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        bad.append(name)


try:
    assert str(paths.STATE).startswith(str(tmp)), paths.STATE
    log, state = logging.getLogger("live"), tmp / "chats"
    state.mkdir()
    reg = chats.ChatRegistry(log, state=state, exe=lambda: None, reaper=False, codex=codex_cli.CodexCli(log), ask_wait=5)
    reg.kit = AgentKit(Config(data / "config.yaml"), log, f"http://127.0.0.1:{PORT}")
    c = reg.create("Жива", str(work), sys.argv[1] if len(sys.argv) > 1 else "gpt-6-luna", "low", "manual", provider="codex")
    c.send("Use only the MCP tools of the server mozok, no shell. 1) Call mozok_guide to see its list of guides, then read one of them. "
           "2) With mozok_ha_states find the ceiling light of the living room. Reply in two lines: the ids of all guides; the entity id and its state.", "live")
    end = time.time() + 240
    while c.busy and time.time() < end:
        time.sleep(0.3)
    for e in c.events:
        print("   ", {k: str(v)[:260] for k, v in e.items() if k not in ("t", "seq")})
    said = " ".join(e.get("text") or "" for e in c.events if e["kind"] == "text")
    used = [e.get("name") for e in c.events if e["kind"] == "tool"]
    check("the turn ended by itself", not c.busy and c.events and c.events[-1]["kind"] == "result")
    check("the guide was read through MCP", any(str(n).endswith("mozok_guide") for n in used))
    check("the home was read through MCP", any(str(n).endswith("mozok_ha_states") for n in used))
    check("the answer names a real guide and the entity of the made-up home", "light.living_ceiling_light" in said and "safety" in said)
    check("nobody was asked: reading needs no approval", not any(e["kind"] == "ask" for e in c.events))
finally:
    if c is not None:
        c.stop()
    stop()
    time.sleep(1)
    shutil.rmtree(tmp, ignore_errors=True)
print("усе гаразд" if not bad else f"не пройшло: {len(bad)}")
sys.exit(bool(bad))
