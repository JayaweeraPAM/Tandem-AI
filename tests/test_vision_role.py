"""Vision calls are on the books and capability-checked: every call is reported on the Model Monitor bus with
its tokens, and a model that rejects images is skipped for the rest of the run instead of being paid for
again. Run: python tests/test_vision_role.py"""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import providers  # noqa: E402
import settings  # noqa: E402
import vision  # noqa: E402
from monitor import bus  # noqa: E402

S = settings.get()
S.data.setdefault("images", {})["vision"] = {"provider": "ollama", "model": "llava"}
vision.forget_capability()


class FakeProv:
    cfg = type("C", (), {"kind": "ollama"})()

    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    def chat(self, model, messages, opts):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def drain():
    out = []
    while True:
        try:
            out.append(bus.q.get_nowait())
        except Exception:
            return out


def usage(pin, pout):
    return providers.Usage(pin, pout)


# -- a good call is reported with its tokens ----------------------------------------------------
res = providers.ChatResult(text="looks fine", usage=usage(1200, 40), model="llava", latency_ms=900)
prov = FakeProv(result=res)
vision.llm.get_provider = lambda pid: prov
drain()
before = bus.tokens_by_role.get(vision.ROLE, 0)
text, err = vision.ask("rate this", [b"\x01\x02"], label="design critique")
assert (text, err) == ("looks fine", "")
ev = drain()
kinds = [e["type"] for e in ev]
assert "call_start" in kinds and "call_end" in kinds, kinds
start = next(e for e in ev if e["type"] == "call_start")
end = next(e for e in ev if e["type"] == "call_end")
assert start["role"] == "vision" and start["model"] == "llava"
assert "design critique: 1 image(s)" in start["prompt"], start["prompt"]
assert end["ok"] and (end["tokens_in"], end["tokens_out"]) == (1200, 40)
assert bus.tokens_by_role[vision.ROLE] - before == 1240, bus.tokens_by_role

# -- tokens the provider does not report are estimated, and flagged as estimated -----------------
prov.result = providers.ChatResult(text="x" * 40, usage=usage(0, 0), model="llava", latency_ms=10)
drain()
vision.ask("p" * 80, [b"\x01"])
end = next(e for e in drain() if e["type"] == "call_end")
assert end["estimated"] and end["tokens_in"] > 0 and end["tokens_out"] > 0, end

# -- a text-only model: refused once, skipped afterwards -----------------------------------------
vision.forget_capability()
bad = FakeProv(error=providers.ProviderError("bad_request", "this model does not support image input"))
vision.llm.get_provider = lambda pid: bad
text, err = vision.ask("rate this", [b"\x01"])
assert text == "" and err.startswith(vision.NO_IMAGES), err
assert bad.calls == 1 and vision.supports_images() is False
text, err = vision.ask("rate this again", [b"\x01"])
assert err == vision.NO_IMAGES and bad.calls == 1, "a known text-only model must not be called again"

# -- an unrelated failure must NOT be remembered as "cannot do images" ---------------------------
vision.forget_capability()
flaky = FakeProv(error=providers.ProviderError("server", "503 upstream unavailable"))
vision.llm.get_provider = lambda pid: flaky
text, err = vision.ask("rate this", [b"\x01"])
assert err.startswith("vision call failed") and vision.supports_images() is True
vision.ask("rate this", [b"\x01"])
assert flaky.calls == 2, "a server outage is not a capability verdict"

# -- no model configured: skipped, and nothing is called ------------------------------------------
S.data["images"]["vision"] = {"provider": "", "model": ""}
vision.forget_capability()
assert vision.ask("p", [b"\x01"]) == ("", vision.SKIPPED)
assert not vision.configured()

print("vision role tests passed")
