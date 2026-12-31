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
    "google": ("client GOCSPX-Vq7kLm2zVq7k", "Vq7kLm2z"),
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
# Повсякденні форми (рецензія AH-228): X — секрет, решта — звичайне оточення.
X = "Vq7kLm2z"
LEAK = ["MQTT_PASS=X", "pass: X", "mqtt_pw=X", "psk: X", "wifi_psk=X", "encryption_key: X", "network_key: [1, X, 3]", "local_key=X", "AccountKey=X", "https://x.test/bot123456789:" + "AAHx-" * 7 + "/getMe",
        "пароль від вайфаю X", "Пароль від Wi-Fi: X", "пароль до NAS: X", "пароль адміна: X", "пароль (гостьовий): X", "паролю: X", "паролем X", "мій пароль X", "password is X", "password X", "Password (admin): X",
        "пароль був X, а став Y9kkLm2z", "X — це пароль від роутера", "password: |\n  X", "password:\n  X", "пароль:\nX", "пароль:\n```\nX\n```", "Пароль від Wi-Fi:\n\n```\nX\n```", "| Пароль | X |", "| Пристрій | Пароль |\n|---|---|\n| Роутер | X |\n| NAS | Y9kk |",
        "<password>X</password>", '{"name":"password","value":"X"}', '{\\"password\\": \\"X\\"}', '"password": ["X"]', "password => X", "пароль → X", "password := X", "Authorization: Token X", "Authorization: ApiKey X", "Cookie: session=X; b=X", "Set-Cookie: sid=X",
        "curl -u admin:X https://a.test", "sshpass -p X ssh a", "mysql -u root -pX", r"net use Z: \\nas\a /user:me X", r"net use Z: \\nas\a X /user:me", "setx MY_PASSWORD X", "password: a,X", "password: a;X", "password: <X>", "password: ${A}X", "postgres://u:p@X@h/db",
        "sk_live_" + "X" * 3, "npm_" + "X" * 3, "hf_" + "X" * 3, "ya29.XX", "tskey-auth-XX", "AGE-SECRET-KEY-1X", "https://hooks.slack.com/services/T0/B0/X", "https://discord.com/api/webhooks/1/X", "http://ha.test/api/webhook/X", "WIFI:S:Дім;T:WPA;P:X;;",
        "токен 8f14e45fceea167a5a36dedd4bea2543", "ключ api kJ8sX", "PuTTY-User-Key-File-3: ssh\nPrivate-Lines: 1\nX\nPrivate-MAC: abc", "key: 'x', token='X'", "пароль: зелений слон X"]
for s in ("пароль — сонечко", "пароль - сонечко", "Пароль від роутера — сонечко", "**Пароль** — сонечко", "Пароль «сонечко»", "ключ від WiFi: сонечко", "парольна фраза: сонечко", "кодове слово: сонечко"):
    check(f"a plain word: {s} -> {ct.mask(s)}", "сонечко" not in ct.mask(s) and ct.mask(ct.mask(s)) == ct.mask(s))
for s in ("логін admin, пароль hunter", "password is hunter", "Ключ WPA2 hunter99", "2FA: hunterhunterhunter", "network key 01:03:05:07:09:0B:0D:0F:00:02:04:06:08:0A:0C:0D hunter".replace(" hunter", "")):
    check(f"a plain latin word: {s} -> {ct.mask(s)}", "hunter" not in ct.mask(s) and "03:05" not in ct.mask(s) and ct.HIDDEN in ct.mask(s))
for s in LEAK:
    text = s.replace("X", X)
    got = ct.mask(text)
    check(f"leak: {s[:50]!r} -> {got[:80]!r}", X not in got and "Y9kk" not in got and "8f14" not in got and "AAHx" not in got and ct.HIDDEN in got)
    check(f"twice: {s[:50]!r} -> {got[:60]!r} -> {ct.mask(got)[:60]!r}", ct.mask(got) == got)
for s in ("код сигналізації: 4821", "код від воріт: 4821", "код домофона - 4821", "alarm code: 4821", "PIN 4821", "пін-код 4821", "код замка 4821", "HomeKit 482-14-821", "gate code is 4821", "пароль: зелений слон 4821", "PIN сигналізації 48 21", "пинкод 4821"):
    check(f"code: {s} -> {ct.mask(s)}", "48" not in ct.mask(s) and "слон" not in ct.mask(s))
for s in ("wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY1", "kJ8sQm2/dkf9dPz0Lr5Tq7Wx1Yc3Vb6Nn4Mm8Hh2Gg+s="):
    check(f"base64 with a slash: {s[:20]}", ct.mask("ось " + s + " і все") == f"ось {ct.HIDDEN} і все")
for s in ("max_tokens: 4096", "tokens: 1500", "Токени: 1200", "basic knowledge of YAML", "Basic configuration", "bearer authentication", "секретар: Олена", "def f(token: str):", "токенізація тексту", "токен — це рядок",
          "password: <your password>", "password: ${DB_PASSWORD}", "core/tests/test_chat_text.py", "C:/Users2/Projects/AIHome2026/tools/mozok/core/Aihome", "sensor.wifi_password_age", "MAC AA:BB:CC:DD:EE:FF", "password is required", "пароль — це слово", "токен — рядок для входу", "AH-228 і AH-275 готові, код ядра змінено", "код помилки 4821", "monkey: banana"):
    check(f"left as is: {s} -> {ct.mask(s)}", ct.mask(s) == s)
import time
for name, s in {"dashes": "-" * 200_000, "dots": "a." * 100_000, "ab12-": "ab12-" * 40_000, "word": "a" * 200_000, "password": "password " * 22_000, "пароль:": "пароль: " * 25_000, "quotes": '"' * 200_000, "pipes": "| a " * 50_000, "url": "a://b:" * 33_000,
                "begin": "-----BEGIN PRIVATE KEY-----" * 7000, "digits": "1" * 200_000, "spaces": "пароль" + " " * 200_000, "lines": "пароль\n" * 28_000, "mixed": "aB1" * 66_000, "amp": "&a" * 100_000, "netuse": "net use " * 25_000, "mysql": "mysql " * 33_000, "code": "код від " * 25_000, "json": '"name":"' * 25_000, "lt": "<a " * 66_000, "wifi": "WIFI:" * 40_000}.items():
    t0 = time.perf_counter(); ct.mask(s[:20_000]); spent = time.perf_counter() - t0
    check(f"a long line of {name} does not hang the core: {spent:.2f} s", spent < 1.5)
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

for s, gone in (("пароль 4821", "4821"), ("пароль від роутера 48213344", "4821"), ("Пароль до сейфа 4821.", "4821"), ("пароль від вайфаю sunflower", "sunflower"), ("пароль на гостьову мережу sunflower, якщо що", "sunflower"),
                ("wifi pass is sunflower", "sunflower"), ("my password's hunter", "hunter"), ("пароль від вайфаю sunflower і логін admin", "sunflower"),
                ("пароль від вайфаю Sunflower", "Sunflower"), ("пароль від Wi-Fi sunflower", "sunflower"), ("пароль вайфаю sunflower", "sunflower"), ("The password for wifi is sunflower", "sunflower")):
    check(f"mask: {s}", gone not in ct.mask(s) and ct.HIDDEN in ct.mask(s))
for s in ("пароль від Home Assistant", "пароль для роутера змінено", "tests pass, 12 of 12", "пароль від камери у файлі secrets.yaml"):
    check(f"mask leaves: {s}", ct.mask(s) == s)
check("a statement that a password is needed is a request for it", ct.asks_secret("Потрібен PIN") and ct.asks_secret("Мені потрібен ваш пароль") and not ct.asks_secret("Пароль змінено."))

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
q = chat("q", "x", 1, {"kind": "answer", "req": "1", "allow": True, "answers": {"Який пароль Wi-Fi?": "kavun", "PIN?": "4821", "Колір?": "синій"}}, {"kind": "text", "text": "Бачу роутер. Який у нього пароль?"}, {"kind": "user", "text": "kavun"},
         {"kind": "text", "text": "Дякую."}, {"kind": "user", "text": "kavuny ростуть"}, {"kind": "dropped", "of": [5]}, {"kind": "result", "ok": False, "text": r"збій у C:\Users\Ivan\x"}, {"kind": "text", "text": "```\n" + "рядок " * 5000})
r = ct.to_markdown(q)
check("export: an answer to a question about a password is a secret", "kavun\n" not in r["text"] and "4821" not in r["text"] and "синій" in r["text"] and "kavuny ростуть" in r["text"] and r["hidden"] == 3)
check("export: undelivered, failed, home folder", "агент не отримав" in r["text"] and r"збій у ~\x" in r["text"] and "Ivan" not in r["text"])
check("export: a cut code block is closed", r["text"].count("```") == 2 and "…(обрізано)" in r["text"])
for ask, words in (("Напишіть, будь ласка, пароль від камери.", "кіт барвінок"), ("Назвіть код воріт.", "вісім"), ("Мені потрібен пароль від роутера:", "калинка, а логін admin"), ("Send me the password.", "kitty")):
    check(f"export: a short answer to «{ask}»", words not in ct.to_markdown(chat("w", "x", 1, {"kind": "text", "text": ask}, {"kind": "user", "text": words}))["text"])
check("export: an ordinary answer stays", "так, давай" in ct.to_markdown(chat("w", "x", 1, {"kind": "text", "text": "Пароль змінено."}, {"kind": "user", "text": "так, давай"}))["text"])
check("known: only what is secret by name", sorted(ct._leaves({"telegram": {"bot_token": "aaa", "chat": 5}, "ha_user": "homeassistant", "mqtt_password": 123456, "list": [{"api_key": "bbb"}]})) == ["123456", "aaa", "bbb"])
check("known secrets never fail without a home", isinstance(ct.known_secrets(None), list))
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
