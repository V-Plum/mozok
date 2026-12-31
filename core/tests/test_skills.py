"""Скіли для агентів (AH-184): склад, власні версії, запуск агентів, міст MCP і знеособленість."""
import json, logging, os, pathlib, re, subprocess, sys, threading, tomllib, http.server
import _env
from aihome_cc import skills as s, agent_gateway as g, mcp_http

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

rows = s.catalog()
check("постачено 11, усі читаються", len(rows) == 11 and not any(r["error"] or r["own"] for r in rows))
check("для кожного є назва людською мовою", {r["id"] for r in rows} == set(s.TITLES))
check("описи — в межах переліку Claude Code й Codex", all(40 < len(r["description"]) <= 500 for r in rows) and sum(len(r["description"]) for r in rows) < 5000)
texts = {r["id"]: (r["dir"] / "SKILL.md").read_text(encoding="utf-8") for r in rows}
check("не довші за 500 рядків", all(t.count("\n") < 500 for t in texts.values()))
check("name у заголовку = тека", all(s.parse(t)[0]["name"] == i for i, t in texts.items()))

# інструменти, які згадано в текстах, справді існують
tools = {"mozok_" + n for n in g.TOOLS} | {"mozok_approval_wait"}
used = {w for t in texts.values() for w in re.findall(r"`(mozok_[a-z_]+)`", t)}
check(f"згадані інструменти існують {sorted(used - tools)}", used and used <= tools)
check("посилання на скіли існують", {w for t in texts.values() for w in re.findall(r"(?:skill|See|skills:) `([a-z-]+)`", t)} <= set(texts))

# знеособленість: жодних адрес, імен, сутностей живого дому
whole = "\n".join(texts.values())
leaks = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|[\w.]+@[\w.]+\.\w+|\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b|\b(?:AH|INFRA|ZK)-\d+|[A-Za-z0-9_\-]{40,}|[A-Z]:\\|[а-яіїєґ]", whole, re.I)
check(f"немає адрес, пошт, тікетів, шляхів {leaks[:5]}", not leaks)
ents = {e for e in re.findall(r"\b((?:light|switch|sensor|binary_sensor|automation|script|lock|cover|climate|camera|person|media_player)\.[a-z0-9_]+)", whole)}
check(f"сутності лише вигадані {sorted(ents)}", all(e.split('.')[1].startswith(("example", "turn_o")) for e in ents))
house = pathlib.Path(os.environ.get("MOZOK_PRIVATE_WORDS", ""))
if house.is_file():
    words = [w.strip().lower() for w in house.read_text(encoding="utf-8").splitlines() if w.strip()]
    check("немає слів із приватного списку", not [w for w in words if re.search(rf"\b{re.escape(w)}\b", whole.lower())])

# довідник через MCP
top = s.guide(None)["topics"]; check("довідник: перелік", len(top) == 11)
check("довідник: текст без заголовка", s.guide("safety")["text"].startswith("# Safety"))
try: s.guide("../x"); check("чужа тема", False)
except s.SkillError: check("чужа тема", True)

# плагін і власні версії
def own(name, text): (s.OWN / name).mkdir(parents=True, exist_ok=True); (s.OWN / name / "SKILL.md").write_text(text, encoding="utf-8")
root = s.build(); f = root / "skills" / "safety" / "SKILL.md"
check("плагін зібрано", json.loads((root / ".claude-plugin/plugin.json").read_text())["name"] == "mozok" and f.is_file())
m = f.stat().st_mtime_ns; s.build(); check("незмінене не переписується", f.stat().st_mtime_ns == m)
own("safety", "---\nname: safety\ndescription: Мої правила безпеки для цього дому, читати першими.\n---\nМоє\n")
own("pool", "---\ndescription: Басейн.\n---\nНасос\n")
s.build(); check("власний заступає постачений", "Моє" in f.read_text(encoding="utf-8") and (root / "skills/pool/SKILL.md").is_file())
d = {r["id"]: r for r in s.catalog()}; check("позначено власні", d["safety"]["own"] and d["safety"]["replaces"] and d["pool"]["own"] and not d["pool"]["replaces"])
own("safety", "без заголовка"); s.build(); d = {r["id"]: r for r in s.catalog()}
check("зламаний власний не забирає постачений", "# Safety" in f.read_text(encoding="utf-8") and "не читається" in d["safety"]["error"])
import shutil; shutil.rmtree(s.OWN); s.build(); check("прибраний власний зникає", not (root / "skills/pool").exists() and len(s.catalog()) == 11)

# запуск агентів
class Conf(dict):
    def get(self, k, d=None): return dict.get(self, k, d)
    def set(self, k, v): self[k] = v
conf = Conf(); reg = [False]
kit = s.AgentKit(conf, logging.getLogger("t"), "http://127.0.0.1:1", lambda: reg[0])
mf = _env.DATA / "m.json"; a = kit.claude_args(mcp_file=mf)
check("claude: плагін, сервер, дозвіл", a[0] == "--plugin-dir" and "--mcp-config" in a and "--allowedTools=mcp__mozok" in a)
srv = json.loads(mf.read_text(encoding="utf-8"))["mcpServers"]["mozok"]; check("у файлі сервера немає токена", "agent_token" in srv["env"]["MOZOK_AGENT_TOKEN_FILE"] and set(srv["env"]) == {"MOZOK_CORE", "MOZOK_AGENT", "MOZOK_AGENT_TOKEN_FILE"})
check("розмова: без власного --mcp-config", "--mcp-config" not in kit.claude_args())
reg[0] = True; check("уже зареєстровано — лише скіли", len(kit.claude_args(mcp_file=mf)) == 2 and kit.servers("x") == {}); reg[0] = False
kit.set_enabled(False); check("вимкнено — без скілів, сервер лишається", "--plugin-dir" not in kit.claude_args() and kit.servers("x")); kit.set_enabled(True)
c = kit.codex_args(); t = tomllib.loads("\n".join(x for x in c if x != "-c")); check("codex: чинний TOML", t["mcp_servers"]["mozok"]["command"].endswith(".exe" if os.name == "nt" else pathlib.Path(sys.executable).name) and t["mcp_servers"]["mozok"]["env"]["MOZOK_AGENT"] == "Codex")
os.environ["CLAUDE_CONFIG_DIR"] = str(_env.DATA)
(_env.DATA / ".claude.json").write_text(json.dumps({"mcpServers": {"x": {"args": [str(s.paths.DATA / "mcp_server.py")]}}}), encoding="utf-8")
check("реєстрацію знайдено", s.registered()); (_env.DATA / ".claude.json").write_text("{}"); check("реєстрації немає", not s.registered())

# міст: справжній процес, заступник ядра
seen = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); seen.append((self.path, self.headers.get("Authorization"), self.headers.get("X-Mozok-Client"), body))
        class GW:
            @staticmethod
            def call(tool, args, actor): return {"status": "ok", "result": s.guide((args or {}).get("topic"))}
        out = mcp_http.handle(GW, body, "mcp:т")
        self.send_response(200 if out else 202); self.end_headers(); self.wfile.write(json.dumps(out).encode() if out else b"")
    def log_message(self, *a): pass
srvr = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srvr.serve_forever, daemon=True).start()
(_env.DATA / "tok").write_text("T" * 40)
def bridge(core, *msgs):
    return [json.loads(x) for x in subprocess.run([sys.executable, str(s.paths.CODE / "aihome_cc" / "mcp_bridge.py")], input="\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n",
            capture_output=True, encoding="utf-8", timeout=30, env={**os.environ, "MOZOK_CORE": core, "MOZOK_AGENT": "Агент", "MOZOK_AGENT_TOKEN_FILE": str(_env.DATA / "tok")}).stdout.splitlines()]
core = f"http://127.0.0.1:{srvr.server_port}"
out = bridge(core, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "mozok_guide", "arguments": {"topic": "safety"}}})
check("міст: три відповіді на три запити", [o["id"] for o in out] == [1, 2, 3] and len(seen) == 4)
check("міст: інструкції ведуть до довідника", "mozok_guide" in out[0]["result"]["instructions"])
names = {x["name"] for x in out[1]["result"]["tools"]}; check("міст: каталог повний", tools <= names and "mozok_ha_config_save" in names)
check("міст: текст скіла дійшов", "Physical risk" in out[2]["result"]["structuredContent"]["result"]["text"])
check("міст: токен і назва агента", seen[0][1] == "Bearer " + "T" * 40 and seen[0][2].startswith("%D0"))
out = bridge("http://127.0.0.1:9", {"jsonrpc": "2.0", "id": 7, "method": "ping"}); check("ядро лежить — відповідь, а не тиша", out[0]["id"] == 7 and "не відповідає" in out[0]["error"]["message"])

print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))
