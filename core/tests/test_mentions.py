"""Згадки через @ (AH-226): пошук сутностей і файлів, без секретів і без звернень до справжнього дому."""
import os, sys, pathlib, tempfile, threading, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import mentions as m, ha_tools

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def settle(fn, sec=4):
    end = time.time() + sec
    while time.time() < end and not fn(): time.sleep(0.02)
    return fn()
idle = lambda: not m._ents_building and not m._building

clock = [1000.0]; m._clock = lambda: clock[0]
calls = [0]
STATES = [{"entity_id": "light.kitchen_led", "state": "on", "attributes": {"friendly_name": "Кухня   LED\nстрічка"}},
          {"entity_id": "automation.kitchen_motion", "state": "on", "attributes": {"friendly_name": "Кухня: рух"}},
          {"entity_id": "sensor.bath_humidity", "state": "50", "attributes": {}},
          {"entity_id": "switch.led_garage", "state": "off", "attributes": {"friendly_name": "Гараж"}},
          {"entity_id": "sensor.fridge_temp", "state": "4", "attributes": {"friendly_name": "Холодильник"}},
          {"entity_id": "bad id", "state": "x"}, {"state": "y"}, "junk", None, {"entity_id": "sensor.odd", "attributes": "not a dict"}]
def states():
    calls[0] += 1
    return STATES
ha_tools._states = states
ha_tools._registry = lambda: {"light.kitchen_led": {"area": "Кухня"}, "sensor.bath_humidity": {"area": "Ванна"}, "sensor.fridge_temp": {"area": "Кухня"}}

ids = lambda q, cwd="", **kw: [x["id"] for x in m.search(q, cwd, **kw)["items"]]
check("an empty query gives nothing and does not touch the home", m.search("", "")["items"] == [] and m.search("   ", "")["items"] == [] and calls[0] == 0)
got = m.search("kitchen", "")["items"]
check("entities are found by id, automations first, with name and area", [x["id"] for x in got] == ["automation.kitchen_motion", "light.kitchen_led"]
      and got[0]["kind"] == "automation" and got[1] == {"kind": "entity", "id": "light.kitchen_led", "name": "Кухня LED стрічка", "where": "Кухня"})
check("search by the friendly name and by the area, any case", ids("гараж") == ["switch.led_garage"] and ids("ВАННА") == ["sensor.bath_humidity"])
check("named so beats merely being in that area", ids("кух") == ["automation.kitchen_motion", "light.kitchen_led", "sensor.fridge_temp"])
check("exact beats prefix beats substring", ids("led")[0] == "switch.led_garage" and ids("kitchen_led") == ["light.kitchen_led"])
check("broken rows from the home are skipped, not a crash", ids("bad") == [] and ids("odd") == [] and ids("nothing-like-this") == [])
n = calls[0]; clock[0] += 30; m.search("led", "")
check("the entity list is cached for a minute", calls[0] == n)
clock[0] += 40; m.search("led", ""); settle(idle)
check("then it is read again, in the background", calls[0] == n + 1)
# дім завис: запити не чекають і не множать звернень; старий перелік лишається
gate = threading.Event()
def hung():
    calls[0] += 1; gate.wait(5); raise OSError("дім не відповідає")
ha_tools._states = hung
clock[0] += 100; n = calls[0]; t0 = time.time()
res = [ids("led") for _ in range(25)]
check("a hung home blocks nobody: every search answers at once from memory, with one request to the home", time.time() - t0 < 1.0 and calls[0] == n + 1
      and all(r and r[0] == "switch.led_garage" for r in res))
gate.set(); settle(idle)
n = calls[0]; ids("led")
check("after a failure the old list stays and the home is not asked again for a minute", ids("led")[0] == "switch.led_garage" and calls[0] == n)
ha_tools._states = states
def no_reg(): raise OSError("реєстр")
ha_tools._registry = no_reg
clock[0] += 100; ids("led"); settle(idle); time.sleep(0.05)
check("states without the registry still give entities, just without areas", ids("kitchen_led") == ["light.kitchen_led"] and m.search("kitchen_led", "")["items"][0]["where"] == "")
m._ents = None
ha_tools._states = lambda: (_ for _ in ()).throw(OSError("x"))
check("a home that never answered means no entities, not an error", m.search("led", "")["items"] == [])
ha_tools._states = states; ha_tools._registry = lambda: {}; m._ents = None

tmp = pathlib.Path(tempfile.mkdtemp())
KEEP = ("docs/scripts.md", "docs/deep/Notes.MD", "repo/automations.yaml", "README.md", "src/lib/state/store.ts", "src/router/index.ts", "src/tokens.css",
        "core/secrets.py", "src/PasswordField.svelte", "my notes.txt", "repo/keyboard.py")
HIDE = ("ha_agent/credentials.txt", "keys/app.pem", "repo/secrets.yaml", "repo/.env.local", "repo/id_ed25519", "repo/id_ed25519.pub", "repo/cert.p12",
        "node_modules/x/index.js", ".git/config", ".claude/projects/a/session.jsonl", "repo/log.jsonl", "repo/api_token.txt", "repo/my passwords.txt",
        "Work_VPN.txt", "repo/wg0.conf", "repo/client.ovpn", "repo/api_key.txt", "repo/openai_api.txt", "repo/.netrc", "repo/known_hosts", "repo/putty.ppk",
        "repo/service-account.json", "repo/cookies.sqlite", ".storage/auth", ".vscode/settings.json", "SSH/config", "Keys/x.txt", "state/api.txt", "build/out.js",
        "control-center/config.yaml", "atlassian/readme.md", "repo/agent_tokens.json", "repo/bad`name.md", "restic-password.txt")
for rel in KEEP + HIDE:
    p = tmp / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text("x", encoding="utf-8")
cwd = str(tmp)
listed = set(m._walk(cwd))
check("every ordinary file is indexed, including code that merely has token/secret/state/router in its path", listed == set(KEEP))
check("nothing secret-looking and nothing from service folders is indexed", not (listed & set(HIDE)))
check("files of the chat folder are found by name, with forward slashes", ids("scripts", cwd) == ["docs/scripts.md"] and ids("notes.md", cwd) == ["docs/deep/Notes.MD"])
row = [x for x in m.search("automations", cwd)["items"] if x["kind"] == "file"][0]
check("a file row says its name and folder", row == {"kind": "file", "id": "repo/automations.yaml", "name": "automations.yaml", "where": "repo"})
check("closer files come first: the walk is breadth-first", m._walk(cwd)[:2] == ["my notes.txt", "README.md"])
check("a path part can be the query; the result is capped; a bad limit is harmless", "docs/scripts.md" in ids("docs", cwd) and len(m.search("s", cwd, limit=3)["items"]) == 3
      and len(m.search("s", cwd, limit=999)["items"]) <= 30 and len(m.search("s", cwd, limit=0)["items"]) == 1 and m.search("s", cwd, limit="x")["items"])
STATES += [{"entity_id": f"sensor.readme_like_{k}", "state": "1", "attributes": {}} for k in range(40)]
m._ents = None
got = m.search("readme", cwd)["items"]
check("a long list of entities does not push every file out", len(got) == m.LIMIT and any(x["kind"] == "file" and x["id"] == "README.md" for x in got))
(tmp / "docs" / "new.md").write_text("x", encoding="utf-8")
check("the file list is cached for two minutes", ids("new.md", cwd) == [])
clock[0] += m.FILE_TTL + 1; ids("new.md", cwd); settle(idle)
check("then refreshed in the background", ids("new.md", cwd) == ["docs/new.md"])
real_walk = m._walk; walks = [0]
def slow(c):
    walks[0] += 1; time.sleep(0.3); return real_walk(c)
m._walk = slow; m._files.clear()
ths = [threading.Thread(target=lambda: ids("scripts", cwd)) for _ in range(8)]
for t in ths: t.start()
for t in ths: t.join()
settle(idle)
check("many searches on a cold folder start one walk", walks[0] == 1)
def broken(c): walks[0] += 1; raise RuntimeError("диск")
m._walk = broken; m._files.clear(); n = walks[0]
for _ in range(5): ids("scripts", cwd); settle(idle)
check("a walk that fails is remembered too, not retried on every key", walks[0] == n + 1 and ids("scripts", cwd) == [])
m._walk = real_walk; m._files.clear()
old_cap = m.MAX_FILES; m.MAX_FILES = 3
check("a huge folder is cut at the cap, shallow files kept", len(m._walk(cwd)) == 3 and "README.md" in m._walk(cwd))
m.MAX_FILES = old_cap
for k in range(12): m._file_list(str(tmp / "docs") if k == 0 else str(tmp / ("nope%d" % k))); settle(idle)
check("only a few folders are kept in memory", len(m._files) <= 8)
try:
    os.symlink(str(tmp / "repo"), str(tmp / "link"), target_is_directory=True); linked = True
except OSError:
    linked = False
check("a linked folder is not followed", not linked or not any(f.startswith("link/") for f in m._walk(cwd)))
check("a folder that does not exist gives no files and no error", [x for x in m.search("scripts", str(tmp / "nope"))["items"] if x["kind"] == "file"] == [])
check("an over-long query is cut, odd characters do not break it", m.search("a" * 500 + "\n../..\\x", cwd)["items"] == [])
check("names with secrets are recognised", all(m.secret_name(x) for x in ("credentials.txt", "x.PEM", ".env", "id_rsa", "API_TOKEN", "a.key", "restic-password.txt", "t.jsonl",
      "Work_VPN.txt", "wg0.conf", "api_key.txt", "openai_api.txt", "known_hosts", "x.kdbx", "agent_tokens.json", "secrets.yaml"))
      and not any(m.secret_name(x) for x in ("scripts.md", "keyboard.py", "environment.md", "monkey.txt", "tokens.css", "secrets.py", "PasswordField.svelte", "tokenizer.py")))

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
