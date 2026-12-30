"""Ізоляція тестів: код — із цього репозиторію, дані — в одноразовій теці. Імпортувати ПЕРШИМ.

MOZOK_DATA задається безумовно: у терміналі агента ця змінна вже вказує на справжні дані Mozok.
"""
import atexit
import os
import pathlib
import shutil
import sys
import tempfile

CORE = pathlib.Path(__file__).resolve().parents[1]
DATA = pathlib.Path(tempfile.mkdtemp(prefix="mozok-test-"))
(DATA / "state").mkdir()
(DATA / "state" / "api_token").write_text("t" * 43, encoding="ascii")
os.environ["MOZOK_DATA"] = str(DATA)
os.environ["MOZOK_HOUSE"] = ""
for k in ("HA_URL", "HA_TOKEN", "AIHOME_HA_CREDENTIALS"):
    os.environ.pop(k, None)
sys.path.insert(0, str(CORE))
atexit.register(lambda: shutil.rmtree(DATA, ignore_errors=True))
