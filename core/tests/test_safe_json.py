"""AH-321: рядок від агента не ламає сторінок власника: NaN, половина емоджі, тисячі дужок."""
import json, logging, os, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chats, safe_json as S
from aihome_cc.adapters.http_base import _Json

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
def refused(text):
    try: S.loads(text); return False
    except ValueError: return True
def strict(raw): return json.loads(raw.decode("utf-8"), parse_constant=lambda n: 1 / 0)
check("ordinary JSON is as before", S.loads('{"a": [1, 2.5, "ї\\ud83d\\ude00", null, true]}') == {"a": [1, 2.5, "ї😀", None, True]} and S.loads(b'{"a": "\\u0457"}') == {"a": "ї"})
check("not a number is refused", all(map(refused, ('{"a": NaN}', "[Infinity]", "[-Infinity]", "[1e999]", b"[-1e999]", "nope"))))
check("half an emoji becomes a question mark", S.loads('{"a": "x\\ud800", "\\uDC00": 1}') == {"a": "x?", "?": 1} and S.loads(b'["\\ud800"]') == ["?"])
check("too deep is refused", refused("[" * 200_000) and refused("[" * 150 + "]" * 150) and S.loads("[" * 50 + "]" * 50))
check("a page outlives an odd value", strict(S.dumps({"a": float("nan"), "b": [float("inf"), 1.5], "c": ("x\ud800",), "d": "ї"})) == {"a": None, "b": [None, 1.5], "c": ["x?"], "d": "ї"} and strict(_Json({"a": float("nan")}).body) == {"a": None})

tmp = pathlib.Path(tempfile.mkdtemp()); log = logging.getLogger("t"); log.disabled = True
reg = chats.ChatRegistry(log, state=tmp, reaper=False, exe=lambda: "claude") if "exe" in chats.ChatRegistry.__init__.__code__.co_varnames else chats.ChatRegistry(log, state=tmp, reaper=False)
c = reg.create(cwd=str(tmp))
class Proc:
    stderr = ()
    def __init__(self, *lines): self.stdout = iter(lines)
    def wait(self): return 0
    def poll(self): return 0
text = lambda t: '{"type": "assistant", "message": {"content": [{"type": "text", "text": "%s"}]}}\n' % t
c._read(Proc(text("\\ud800 раз"), '{"type": "result", "total_cost_usd": NaN, "usage": {"input_tokens": NaN}}\n', '{"type": "rate_limit_event", "rate_limit_info": {"utilization": 1e999, "status": "allowed"}}\n', "[" * 200_000 + "\n", "[]\n", "5\n", text("два")))
said = [e.get("text") for e in c.events if e["kind"] == "text"]
check("the reader goes on after every odd line", said == ["? раз", "два"], said)
for name, page in (("the chat", c.view(0)), ("the list", reg.describe())): check(f"{name} is still a page a browser reads", strict(_Json(page).body) and json.dumps(page, allow_nan=False, ensure_ascii=False).encode())
check("and it is kept on disk", "два" in c.file.read_text(encoding="utf-8"))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
