"""AH-228: пошук у всіх розмовах і експорт у Markdown із прихованими секретами. Усі «секрети» тут вигадані."""
import sys, threading, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chat_text as ct

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

# ---- приховування ----
J = "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJpc3MiOiJhYmMifQ" + ".s5Zk3_x9QpLw"
SECRET = {
    "jwt": (f"ось {J} кінець", J), "bearer": ("Authorization: Bearer abcdef0123456789xyz", "abcdef0123456789xyz"),
    "basic": ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
    "env": ("HA_TOKEN=abc123def", "abc123def"), "yaml": ("mqtt_password: hunter2", "hunter2"), "yaml quoted": ('password: "два слова тут"', "два слова"),
    "json": ('{"api_key": "q1w2e3", "x": 1}', "q1w2e3"), "json escaped": ('{"password": "a\\"b c"}', "b c"), "ukrainian": ("Пароль: Калина77", "Калина77"), "ukrainian dash": ("пароль — Калина77", "Калина77"),
    "markdown": ("**Пароль:** `Калина77`", "Калина77"), "markdown inside": ("**пароль**: Калина77", "Калина77"), "url user": ("rtsp://admin:s3cr3t@192.0.2.7/live", "s3cr3t"), "url query": ("https://x.test/a?token=zzz111&b=2", "zzz111"),
    "flag": ("tool --password qwerty1 --x", "qwerty1"), "sk": ("sk-" + "a1B2" * 6, "a1B2a1B2"), "github": ("ghp_" + "aB3" * 10, "aB3aB3"),
    "telegram": ("1234567890:" + "AbC-1" * 7, "AbC-1AbC-1"), "pem": ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "MIIabc"),
    "cut pem": ("-----BEGIN PRIVATE KEY-----\nMIIabc", "MIIabc"), "pin": ("PIN-код: 4821", "4821"), "door": ("код замка: 4821", "4821"), "random": ("x Zq8Rk2Lm9Tn4Vb7Wc1Xd5Yf3Gh6Jj0Pp x", "Zq8Rk2"),
}
for name, (text, secret) in SECRET.items():
    got = ct.mask(text)
    check(f"hidden: {name}", secret not in got and ct.HIDDEN in got)
    check(f"masking twice changes nothing: {name}", ct.mask(got) == got)
check("a known value is hidden however it is written", "vidro" not in ct.mask("слово vidro-sad усередині", ["vidro-sad"]))
for text in ("коміт 637646b0f2a9c1d4e8b7a6f5c4d3e2f1a0b9c8d7", "password: !secret mqtt_password", "Котел тримає 1,5 бар: усе гаразд.", "sensor.living_room_temperature_and_humidity_combined_average",
             r"C:\Users\demo\notes\boiler.md", "Час 12:30, дата 2026-12-31"):
    check(f"left as is: {text[:30]}", ct.mask(text) == text)
check("the rest of a line survives", ct.mask("https://x.test/a?token=zzz111&b=2") == f"https://x.test/a?token={ct.HIDDEN}&b=2" and ct.mask("rtsp://admin:s3cr3t@192.0.2.7/live").endswith("@192.0.2.7/live"))

# ---- пошук ----
def chat(cid, title, last, *events):
    return types.SimpleNamespace(meta={"id": cid, "title": title, "last": last, "created": 1}, lock=threading.RLock(), events=[{"seq": i + 1, "t": 100 + i, **e} for i, e in enumerate(events)])
a = chat("a", "Котел", 10, {"kind": "user", "text": "Чому падає тиск у КОТЛІ?"}, {"kind": "tool", "name": "Bash", "input": {"command": "cat тиск"}}, {"kind": "tool_result", "text": "тиск 1.2"},
         {"kind": "text", "text": "Тиск повільно падає: " + "дрібниця " * 40 + "підтікає клапан"}, {"kind": "text", "text": "тиск у субагента", "parent": "x"})
b = chat("b", "Тиск у шинах", 20, {"kind": "user", "text": "Комп’ютер гаразд?"})
got = ct.search([a, b], "тиск")
check("newest conversation first; the title counts", [x["chat"] for x in got] == ["b", "a"] and got[0]["in_title"] and not got[0]["hits"])
check("only words of the person and the agent are searched", [h["seq"] for h in got[1]["hits"]] == [4, 1] and [h["who"] for h in got[1]["hits"]] == ["agent", "user"])
check("the piece around the match keeps its case", got[1]["hits"][1]["match"] == "тиск" and got[1]["hits"][1]["before"] == "Чому падає " and got[1]["hits"][0]["match"] == "Тиск")
check("all words must be there, in any order", [h["seq"] for h in ct.search([a], "клапан тиск")[0]["hits"]] == [4] and ct.search([a], "клапан шини") == [])
check("any apostrophe finds any other", len(ct.search([b], "комп'ютер")) == 1)
check("one letter or nothing finds nothing", ct.search([a, b], "т") == [] and ct.search([a, b], "  ") == [] and ct.search([a, b], None) == [])
many = chat("m", "x", 5, *({"kind": "user", "text": "світло"} for _ in range(9)))
check("a chatty conversation does not flood the list", len(ct.search([many], "світло")[0]["hits"]) == ct.PER_CHAT and ct.search([many], "світло")[0]["more"] == 9 - ct.PER_CHAT)

# ---- експорт ----
e = chat("e", "Ключі: дім / 1", 1, {"kind": "user", "text": "пароль: Калина77", "files": [{"name": "plan.pdf"}]}, {"kind": "tool", "name": "Read", "input": {"file": "secrets"}}, {"kind": "tool_result", "text": "ВИВІД-ІНСТРУМЕНТА"},
         {"kind": "thought", "text": "ДУМКИ"}, {"kind": "ask", "req": "1", "name": "Bash"}, {"kind": "answer", "req": "1", "allow": False, "message": "ні, token=abc123"},
         {"kind": "answer", "req": "2", "allow": True, "answers": {"Яка кімната?": "Спальня"}}, {"kind": "ask", "req": "3", "name": "ExitPlanMode", "plan": True, "plan_text": "Крок 1"}, {"kind": "text", "text": "Готово. Ключ відомий-ядру-1"})
r = ct.to_markdown(e, ["відомий-ядру-1"], "uk", 1e9)
check("export: secrets are hidden and counted", "Калина77" not in r["text"] and "abc123" not in r["text"] and "відомий-ядру-1" not in r["text"] and r["hidden"] == 3)
check("export: tool output and thoughts stay out, their number is told", "ВИВІД" not in r["text"] and "ДУМКИ" not in r["text"] and "Дій агента: 1" in r["text"])
check("export: decisions, answers, plans and attachments are there", all(x in r["text"] for x in ("Відмовлено: `Bash`", "**Яка кімната?**", "Крок 1", "plan.pdf")) and r["messages"] == 2)
check("export: a file name any system accepts", r["name"] == "Ключі-дім--1.md" and ct.to_markdown(chat("z", "///", 1))["name"] == "mozok.md")
check("export: english", all(x in ct.to_markdown(e, (), "en")["text"] for x in ("### Owner", "### Agent", "Agent actions: 1", "Denied")))
check("known secrets never fail without a home", isinstance(ct.known_secrets(None), list))
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
