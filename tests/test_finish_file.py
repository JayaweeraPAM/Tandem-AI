"""A long file must be FINISHED: continuation after an output-limit cut, no base64 blobs, runaway generations
cut off early and retried with a clear correction. Run: python tests/test_finish_file.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import file_mode  # noqa: E402
import llm  # noqa: E402
import write_guard  # noqa: E402
from plan import Plan  # noqa: E402

NL = "\n"
GOOD = NL.join([
    "<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="UTF-8">', "<title>Kiln Coffee</title>",
    '<link rel="stylesheet" href="style.css">', "</head>", "<body>",
    '<header class="site-header"><nav class="nav"><button id="hamburger" aria-label="Toggle menu">Menu</button></nav></header>',
    "<main>", '<section id="hero"><h1>Kiln Coffee</h1><p>Small-batch roasting.</p></section>',
    '<section id="menu"><h2>Menu</h2>',
    '<article class="card"><div class="img-placeholder"></div><h3>Espresso</h3><p>Dark and sweet.</p></article>',
    '<article class="card"><div class="img-placeholder"></div><h3>Flat white</h3><p>Silky.</p></article>',
    '<article class="card"><div class="img-placeholder"></div><h3>Cold brew</h3><p>Steeped 18 hours.</p></article>',
    "</section>", '<section id="about"><h2>About</h2><p>We roast on Tuesdays.</p></section>', "</main>",
    "<footer><p>12 Ember Lane</p></footer>", "</body>", "</html>", ""])
GOAL = "Build a single-page landing page for Kiln Coffee with plain HTML, CSS and JS. Warm dark palette."


class UI:
    def __init__(self):
        self.current_workspace_path = tempfile.mkdtemp()
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state, self.plan_brief, self.design_system, self.design_ctx = {}, {}, "", {}
        self.logs = []

    def log_terminal(self, m, tag="info"): self.logs.append(m)
    def log_ai_status(self, *a): pass
    def log_ai_step(self, *a): pass
    def log_ai_result(self, *a): pass
    def log_tool_call(self, *a): pass
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def show_llm_error(self, d): self.logs.append("LLM ERROR")
    def ask_user(self, t, m, b): return b[-1]


step = Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [{
    "id": "s1", "title": "Create index.html", "instruction": "Write index.html with header, hero, 3 cards, about, footer.",
    "files": ["index.html"]}]}).steps[0]


def produce(replies):
    ui = UI()
    prompts, calls, q = [], [], list(replies)

    def fake(role, prompt, notify=None, stop=None, agent="", messages=None, temperature=None, max_tokens=None):
        prompts.append(messages)
        calls.append(max_tokens)
        text, reason = q.pop(0)
        return {"response": text, "done_reason": reason, "eval_count": 1}
    agent_core.call_role = fake
    ok, note = agent_core._produce_file(ui, GOAL, step, "index.html", agent_core.RunState())
    f = Path(ui.current_workspace_path) / "index.html"
    return ok, (f.read_text(encoding="utf-8") if f.is_file() else None), prompts, calls, ui


# ── 1. an output-limit cut is CONTINUED, and the finished file is complete ─────────────────────────────────────────
cut = GOOD.index('<article class="card"><div class="img-placeholder"></div><h3>Flat white')
first = "```html" + NL + GOOD[:cut]                               # no closing fence: the reply was cut off
rest = "```html" + NL + GOOD[cut:] + "```"
ok, text, prompts, calls, ui = produce([(first, "length"), (rest, "stop")])
assert ok and text == GOOD, (ok, (text or "")[-120:])
assert len(prompts) == 2 and calls == [6144, 6144], "more room per reply in file mode"
cont = prompts[1]
assert [m["role"] for m in cont] == ["system", "user", "assistant", "user"]
assert cont[2]["content"].startswith("```") and "Flat white" not in cont[2]["content"]
assert "Continue `index.html` from exactly where you stopped" in cont[3]["content"]
assert any("asking the model to continue" in m for m in ui.logs)

# a continuation that repeats the last line does not duplicate it
overlap_last = GOOD[:cut].rstrip().split(NL)[-1]
ok, text, *_ = produce([("```html" + NL + GOOD[:cut], "length"), ("```html" + NL + overlap_last + NL + GOOD[cut:] + "```", "stop")])
assert ok and text == GOOD and text.count(overlap_last) == 1

# two cuts in a row are still finished
mid = GOOD.index(NL, cut // 2) + 1                            # cut at a line boundary, like a model told to continue "from the next line"
a, b = GOOD[:mid], GOOD[mid:cut]
ok, text, prompts, *_ = produce([("```html" + NL + a, "length"), ("```html" + NL + b, "length"), ("```html" + NL + GOOD[cut:] + "```", "stop")])
assert ok and text == GOOD and len(prompts) == 3

# a server that reports no finish reason at all (some OpenAI-compatible ones do not) is still continued:
# the cut-off reply itself is the signal, so a long file is never retried from scratch forever
assert file_mode.looks_truncated("```html" + NL + GOOD[:cut]) and not file_mode.looks_truncated("```html" + NL + GOOD + "```")
assert not file_mode.looks_truncated("<<<EDIT index.html" + NL + "x")
ok, text, prompts, _, ui = produce([("```html" + NL + GOOD[:cut], ""), ("```html" + NL + GOOD[cut:] + "```", "")])
assert ok and text == GOOD and len(prompts) == 2, (ok, len(prompts))
assert [m["role"] for m in prompts[1]] == ["system", "user", "assistant", "user"], "continued, not retried fresh"

# ── 2. base64 blobs are refused by the write guard, with an actionable message ─────────────────────────────────────
blob = GOOD.replace('<div class="img-placeholder"></div>', '<img src="data:image/svg+xml;base64,' + "PHN2Zz48L3N2Zz4=" * 40 + '">', 1)
msg = write_guard.check_write("index.html", blob, None, False)
assert "base64" in msg and "CSS gradient" in msg and "NOT changed" in msg, msg
ok, text, prompts, *_ = produce([("```html" + NL + blob + "```", "stop"), ("```html" + NL + GOOD + "```", "stop")])
assert ok and text == GOOD and len(prompts) == 2
assert "base64" in prompts[1][1]["content"] and "CSS gradient" in prompts[1][1]["content"], "the retry names the problem"
assert "<<<" not in prompts[1][1]["content"] and "JSON" not in prompts[1][1]["content"]

# ── 3. a runaway generation (the base64 loop in the real run) is cut off early ────────────────────────────────────────
assert llm.runaway("A" * 600) and llm.runaway("cGFnZQ==" * 200)
assert llm.runaway("position: stroke red; write: 100% html=\"100%\" text-align: confident folder; " * 8)
assert not llm.runaway(GOOD * 2)


class Prov:
    class cfg:
        kind = "ollama"
    consumed = 0

    def stream(self, model, messages, opts):
        from providers import StreamChunk
        for i in range(400):
            Prov.consumed += 1
            yield StreamChunk(text="PHN2Zz48L3N2Zz4gPHJlY3Q+" * 4)
        yield StreamChunk(done=True)


res, ttft, est = llm._stream_call(Prov(), "m", "p", None, "coder", 1)
assert res.done_reason == "degenerate" and Prov.consumed < 120, (res.done_reason, Prov.consumed)

# ── 4. a degenerate reply is retried fresh (never continued) with the base64 correction ────────────────────────────────
ok, text, prompts, *_ = produce([("```html" + NL + "<html>" + "AAAA" * 200, "degenerate"), ("```html" + NL + GOOD + "```", "stop")])
assert ok and text == GOOD and len(prompts) == 2
assert [m["role"] for m in prompts[1]] == ["system", "user"], "fresh single-turn retry, no continuation of a loop"
assert "looped or contained a base64 blob" in prompts[1][1]["content"]

# ── 5. a THINKING coder model (qwen3 8B): reasoning is switched off, and reasoning text never breaks salvage ─────────────
import providers  # noqa: E402

assert llm.role_options({"model": "qwen3:8b"}, "ollama", "coder").think is False
assert llm.role_options({"model": "qwen2.5-coder:7b-instruct-q4_K_M"}, "ollama", "coder").think is None
assert llm.role_options({"model": "qwen3:8b"}, "ollama", "planner").think is None, "only the local coder is switched"
prov = providers.OllamaProvider.__new__(providers.OllamaProvider)
payload = prov._payload("qwen3:8b", [{"role": "user", "content": "x"}], providers.ChatOptions(think=False), True)
assert payload["think"] is False
assert "think" not in prov._payload("m", [{"role": "user", "content": "x"}], providers.ChatOptions(), True)


class Spy:
    class cfg:
        kind = "ollama"
    seen = None

    def stream(self, model, messages, opts):
        Spy.seen = messages
        yield providers.StreamChunk(text="ok", done=True)


for model, expect in (("qwen3:8b", True), ("qwen2.5-coder:7b", False)):
    llm._stream_call(Spy(), model, "p", None, "coder", 1, [{"role": "system", "content": "s"}, {"role": "user", "content": "write it"}])
    assert Spy.seen[-1]["content"].endswith("/no_think") == expect, (model, Spy.seen[-1]["content"])

THOUGHT = ("Okay, I need to create the index.html for Kiln Coffee. Let me start by recalling the structure they want." + NL
           + "First, the doctype and html structure. Then the header with nav, a hero, three cards, about, footer." + NL + NL)
body, how = file_mode.salvage(THOUGHT + "```html" + NL + GOOD + "```", "index.html")
assert how == "fence" and body == GOOD, how
assert file_mode.partial_code(THOUGHT + "```html" + NL + GOOD[:300]) == GOOD[:300].rstrip(), "reasoning before the fence is dropped"
assert file_mode.partial_code("<think>hmm</think>" + NL + "```html" + NL + GOOD[:200]) == GOOD[:200].rstrip()
assert file_mode.is_reasoning_only(THOUGHT) and not file_mode.is_reasoning_only(THOUGHT + "```html" + NL + GOOD + "```")
# reasoning that ate the budget, then the code was cut off: the file is still FINISHED by continuation
cut = GOOD.index(NL, 300) + 1
ok, text, prompts, *_ = produce([(THOUGHT + "```html" + NL + GOOD[:cut], "length"), ("```html" + NL + GOOD[cut:] + "```", "stop")])
assert ok and text == GOOD and "Okay, I need" not in prompts[1][2]["content"], "the reasoning is not fed back"
# a reply that is ONLY reasoning is retried with the stronger plain correction
ok, text, prompts, *_ = produce([(THOUGHT, "length"), ("```html" + NL + GOOD + "```", "stop")])
assert ok and text == GOOD and "no explanations or reasoning" in prompts[1][1]["content"]
print("finish file tests passed")

# ── a reply that reasons inside the file is retried, never written ────────────────────────────────────────────
THINKING = GOOD.replace("<main>", "<!-- We need to target the hero here, but we can't without a ref -->\n"
                                  "<!-- Let's switch to a pre-rendered approach instead -->\n<main>")
ok, text, prompts, _, ui = produce([("```html" + NL + THINKING + "```", "stop"),
                                    ("```html" + NL + GOOD + "```", "stop")])
assert ok and text == GOOD and len(prompts) == 2, (ok, len(prompts))
assert "Let's switch" not in (text or ""), "the half-finished version must never reach the file"
assert any("reasons inside the file" in m for m in ui.logs), ui.logs[-4:]
assert "thinks aloud" in prompts[1][1]["content"], "the retry says what was wrong"

# on the LAST attempt it is written rather than losing the step to a format rule
ok, text, prompts, *_ = produce([("```html" + NL + THINKING + "```", "stop")] * file_mode.MAX_TRIES)
assert ok and "Let's switch" in (text or ""), (ok, len(prompts))
print("commentary retry tests passed")
