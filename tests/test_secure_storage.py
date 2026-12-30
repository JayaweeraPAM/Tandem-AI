"""Run: python tests/test_secure_storage.py  (uses a temp APPDATA, a throwaway keyring entry)"""
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import secrets_store  # noqa: E402
import settings  # noqa: E402
from redact import redact, refresh  # noqa: E402

KEY = "sk-or-v1-TESTKEY1234567890abcdef"
PID = "openrouter"
secrets_store.SERVICE = "TandemAI-test"      # never touch real entries

try:
    s = settings.get()
    s.set_provider(PID, enabled=True, headers={"Authorization": "Bearer HDRSECRET123456"})
    secrets_store.set_key(PID, KEY)
    assert secrets_store.get_key(PID) == KEY

    text = open(settings.SETTINGS_FILE, encoding="utf-8").read()
    assert KEY not in text, "key leaked into settings.json"

    refresh()
    for sample in (f"key is {KEY}", f"Authorization: Bearer {KEY}", "x sk-abcdefghijklmnop y",
                   "Bearer abcdef123456", "HDRSECRET123456", "nvapi-abcdefghijkl", "AIza" + "a" * 30):
        out = redact(sample)
        assert "abcdef" not in out.replace("REDACTED", "") or "REDACTED" in out, out
        assert KEY not in out and "HDRSECRET123456" not in out, out
    assert redact("plain text stays") == "plain text stays"

    exp = os.path.join(tmp, "export.json")
    s.export_to(exp)
    e = open(exp, encoding="utf-8").read()
    assert KEY not in e and "HDRSECRET123456" not in e
    s.import_from(exp)

    # the migrated role defaults
    assert s.role("planner")["model"] == "nvidia/nemotron-3.5-lightning:free"
    assert s.role("coder")["model"] == "deepseek-v4.1-flash"
    assert s.role("planner")["provider"] == "openrouter" and s.role("coder")["provider"] == "freepi"
    print("secure storage tests passed")
finally:
    secrets_store.delete_key(PID)
