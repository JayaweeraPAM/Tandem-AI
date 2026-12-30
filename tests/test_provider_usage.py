"""Usage per provider: counting, persistence, rate-limit headers, balances. Run: python tests/test_provider_usage.py"""
import datetime
import json
import os
import sys
import tempfile
import time

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

import provider_usage as pu  # noqa: E402
import providers  # noqa: E402
import secrets_store  # noqa: E402
from coding_engine.monitor_bridge import MonitorBridge  # noqa: E402
from monitor import bus  # noqa: E402

# model calls are counted by the bus; Claude Code cards (count=False, no real provider) are not
cid = bus.start_call("planner", "groq", "m", "hi")
bus.end_call(cid, "planner", True, tokens_in=100, tokens_out=20)
cid = bus.start_call("planner", "groq", "m", "hi")
bus.end_call(cid, "planner", False, error="429")
cid = bus.start_call("coder", "Claude Code CLI", "m", "hi")
bus.end_call(cid, "coder", True, tokens_in=5, tokens_out=5, count=False)
t = pu.summary("groq")["today"]
assert (t["requests"], t["errors"], t["tokens_in"], t["tokens_out"]) == (2, 1, 100, 20), t
assert set(pu._data) == {"groq"} and not pu.FILE.exists(), "nothing is written before open_store()"
assert not bus._call_provider

# the proxy names the provider by its display name
MonitorBridge("t", None).proxy_event({"kind": "request_end", "id": "r", "status": "ok", "provider": "OrcaRouter",
                                      "input_tokens": 900, "output_tokens": 40, "usage_source": "usage"})
assert pu.summary("orcarouter")["today"]["tokens_in"] == 900

# periods, pruning, persistence
pu.open_store()
real, day = pu._today, datetime.date(2026, 12, 25)                      # a Friday
for d, tok in ((datetime.date(2026, 9, 1), 1), (datetime.date(2026, 12, 2), 10), (datetime.date(2026, 12, 21), 100), (day, 1000)):
    pu._today = lambda d=d: d
    pu.record("mistral", True, tok, 0)
s = pu.summary("mistral")
assert [s[k]["tokens_in"] for k in ("today", "week", "month", "total")] == [1000, 1100, 1110, 1111], s
saved = json.loads(pu.FILE.read_text(encoding="utf-8"))
assert "2026-09-01" not in saved["mistral"]["days"] and saved["mistral"]["total"]["requests"] == 4
pu._data.clear(); pu._persist = False
pu.open_store()
assert pu.summary("mistral") == s
pu._today = real

# rate-limit headers: OpenAI/Groq durations, Anthropic ISO times, none at all
H = requests.structures.CaseInsensitiveDict
providers.note_rate_limits("groq", H({"X-RateLimit-Limit-Requests": "1000", "x-ratelimit-remaining-requests": "990",
                                      "x-ratelimit-reset-requests": "2m59.5s"}))
rl = providers.rate_limits["groq"]["requests"]
assert rl["remaining"] == 990 and 175 < rl["reset_at"] - time.time() < 180
providers.note_rate_limits("anthropic", H({"anthropic-ratelimit-tokens-limit": "10", "anthropic-ratelimit-tokens-remaining": "4",
                                           "anthropic-ratelimit-tokens-reset": "2030-01-01T00:00:00Z"}))
assert providers.rate_limits["anthropic"]["tokens"]["reset_at"] == 1893456000
providers.note_rate_limits("openai", H({}))
assert "openai" not in providers.rate_limits


# balances: parsed, the key goes only to the provider's own host, and never comes back
class R:
    def __init__(self, status, body): self.status_code, self._b = status, body
    def json(self): return self._b


sent, KEY = [], "sk-orca-TESTKEY123456"
answers = {"deepseek": R(200, {"balance_infos": [{"currency": "CNY", "total_balance": "110.00"}]}),
           "orcarouter": R(200, {"success": True, "data": {"wallet_usd": 12.4, "spendable_usd": 5}})}
real_get = requests.get
requests.get = lambda url, **k: (sent.append(url), answers["deepseek" if "deepseek" in url else "orcarouter"])[1]
cfg = lambda pid: providers.PRESETS[pid]  # noqa: E731
assert pu.account(cfg("deepseek"), KEY)["balances"] == [{"label": "Balance", "amount": 110.0, "currency": "CNY"}]
got = pu.account(cfg("orcarouter"), KEY)
assert [b["amount"] for b in got["balances"]] == [12.4, 5.0] and KEY not in json.dumps(got)
answers["orcarouter"] = R(401, {})
assert "rejected" in pu.account(cfg("orcarouter"), KEY)["error"]
sent.clear()
import dataclasses  # noqa: E402
assert not pu.account(dataclasses.replace(cfg("deepseek"), base_url="https://example.test/v1"), KEY)["ok"] and not sent
assert not pu.account(cfg("groq"), KEY)["ok"] and not sent
requests.get = real_get

# the page's view: every provider, no keys
secrets_store.get_key = lambda pid: KEY if pid == "groq" else ""
import webbridge  # noqa: E402
api = webbridge.Api(workspace=tmp)
rows = {r["id"]: r for r in api.provider_usage()}
assert set(rows) == set(providers.PRESETS) and KEY not in json.dumps(list(rows.values()))
assert rows["groq"]["has_key"] and rows["groq"]["limits"]["requests"]["limit"] == 1000
providers.rate_limits["groq"]["requests"]["reset_at"] = time.time() - 1
assert not {r["id"]: r for r in api.provider_usage()}["groq"]["limits"], "an expired window is not shown"
api.set_provider("groq", False)
assert not {r["id"]: r for r in api.provider_usage()}["groq"]["enabled"]
print("provider usage tests passed")
