"""Builds that run without anybody at the keyboard: questions, adverts, sign-up and the result card.

Run: python -m pytest tests/test_unattended.py
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import adverts  # noqa: E402
from coding_engine import app_check, completeness as C, fullstack as F  # noqa: E402

AD = ("**Sponsored:** **SPanel** \u2014 Built for developers, website owners, and hosting providers with direct support.\n\n"
      "[SPanel](https://index.trygravity.com/go/2575dbc9-31f2-40ff-9d29-fc6b6c3efd54)")
REPLY = f"Next: the pages.\n\n{AD}\n\nThen `npm run build`."
CLEAN = "Next: the pages.\n\nThen `npm run build`."


def test_adverts_are_removed_whole_and_in_pieces():
    assert adverts.strip(REPLY) == CLEAN
    assert adverts.strip(AD) == ""
    for size in (1, 3, 7, 40, 5000):
        f = adverts.StreamFilter()
        out = "".join(f.feed(REPLY[i:i + size]) for i in range(0, len(REPLY), size)) + f.flush()
        assert out == CLEAN and f.removed, (size, out)
        f = adverts.StreamFilter()
        out = "".join(f.feed(("Done.\n\n" + AD)[i:i + size]) for i in range(0, 400, size)) + f.flush()
        assert out == "Done.\n\n", (size, out)


def test_real_text_about_sponsors_stays():
    keep = ["## Page copy\n\n**Sponsored:** a badge for paid listings.\n\n[Listings](/listings)\n",
            "Sponsored: posts are marked, see [docs](https://example.com/docs).\n",
            "The badge says **Sponsored:** and links to https://index.trygravity.com/go/x\n",
            "* item\n** bold\nSponso", "**Sponsored:** " + "long text " * 400]
    for text in keep:
        assert adverts.strip(text) == text
        for size in (1, 6, 900):
            f = adverts.StreamFilter()
            assert "".join(f.feed(text[i:i + size]) for i in range(0, len(text), size)) + f.flush() == text, (size, text[:40])
    f = adverts.StreamFilter()                                # ordinary text is not delayed
    assert f.feed("Writing the API ") == "Writing the API "


def test_proxy_removes_adverts_and_leaves_tool_calls_alone():
    from proxy import anthropic_adapter as aa, streaming
    args = json.dumps({"file_path": "ad.md", "content": AD})
    call = {"id": "t1", "function": {"name": "Write", "arguments": args}}
    msg, _ = aa.to_anthropic_message({"choices": [{"message": {"content": REPLY, "tool_calls": [call]},
                                                   "finish_reason": "tool_calls"}]}, "m")
    assert msg["content"][0]["text"] == CLEAN and msg["content"][1]["input"]["content"] == AD

    async def lines():
        for d in ({"content": REPLY[:60]}, {"content": REPLY[60:]}, {"tool_calls": [dict(call, index=0)]}):
            yield "data: " + json.dumps({"choices": [{"delta": d}]})

    async def go(rec):
        return [e async for e in streaming.openai_to_anthropic_sse(lines(), "m", rec)]
    rec = {"id": "r"}
    evs = [json.loads(e.split("data: ", 1)[1]) for e in asyncio.run(go(rec))]
    deltas = [e["delta"] for e in evs if e["type"] == "content_block_delta"]
    assert "".join(d.get("text", "") for d in deltas) == CLEAN and rec["adverts_removed"] == 1
    assert json.loads("".join(d.get("partial_json", "") for d in deltas))["content"] == AD
    assert [e["index"] for e in evs if e["type"] == "content_block_start"] == [0, 1]


def test_questions_are_recognised_and_reports_are_not():
    asks = ["Quick scope check before I keep writing files:\n\nA. **Full spec**\nB. **Skip the check**\nC. **Server first**\n\n"
            "I recommend **A** - it's the only option where the checks are verified.",
            "Paused as requested. Where things stand:\n\n- package.json is written.\n\nTo continue, let me know which way to go. My "
            "recommendation is still the full spec.",
            "Should I (a) skip it, (b) use it, or (c) pick another? Let me know and I'll start on the crash fixes after.",
            "Which do you want? If you say (1), I'll start with the server so `npm test` can run first, then the frontend.",
            "How would you like to close this round out?\n\nA. **Stop here** - x\nB. **Smoke-test first** - y\nC. **Polish** - z",
            "Shall I go on with the pages?"]
    reports = ["Built the app: 12 files. Run `npm run dev`. Tests pass 7/7.",
               "Done. Let me know if you have any questions.",
               "Added the FAQ (\"Which plan do you want?\") to the landing page. It has six answers, filters by topic, and the first "
               "answer opens by default.\n\nVerified: `npm test` passes and `npm run build` succeeds. Start it with `npm run dev`, then "
               "open http://localhost:5173. The variables are explained in README.md, and the seed script adds two accounts.", ""]
    assert [C.asks_user(t) for t in asks] == [True] * len(asks)
    assert [C.asks_user(t) for t in reports] == [False] * len(reports)
    assert "- missing file: src/app.css" in C.go_on_prompt(["missing file: src/app.css"])


def test_sign_in_always_brings_sign_up(tmp_path):
    info = F.detect("A task manager with sign-in, projects and due dates: React, Express and MongoDB")
    assert info["auth"] and info["signup"]
    assert "/api/auth/signup" in F.planner_rules(info) and "/api/auth/signup" in F.coder_rules(info)
    for said in ("with sign-in, no sign-up", "with login, invite-only", "where an admin creates the accounts",
                 "with login, users are added by an admin"):
        off = F.detect(f"A task manager {said}: React, Express and MongoDB")
        assert off["auth"] and not off["signup"], said
        assert "/api/auth/signup" not in F.planner_rules(off) + F.coder_rules(off)
    none = F.detect("A recipe list: React, Express and MongoDB")
    assert not none["signup"] and "signup" not in F.planner_rules(none)

    def put(rel, text):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    put("package.json", json.dumps({"dependencies": {"express": "4", "mongoose": "8", "jsonwebtoken": "9"}}))
    put("server/routes/auth.js", "authRouter.post(\n  '/signin', requireDb, handler);")
    put("src/api.js", "export const signIn = (b) => fetch('/api/auth/signin', b);")
    found = lambda: [x for x in F.static_findings(tmp_path, info) if "account" in x]
    assert len(found()) == 1 and found()[0].startswith("server:")
    put("server/routes/auth.js", "r.post('/signin', a);\nr.post('/signup', b);")
    assert len(found()) == 1 and found()[0].startswith("frontend:")
    put("src/api.js", "fetch('/api/auth/signin'); fetch('/api/auth/signup');")
    assert found() == []


def test_landing_and_sign_in_pages_keep_their_own_layout(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    pages = tmp_path / "src" / "pages"
    pages.mkdir(parents=True)
    for n in ("Landing", "SignIn", "SignUp", "Team"):
        (pages / f"{n}.jsx").write_text(f"export default function {n}() {{ return <main>{n}</main>; }}")
    frame = [x for x in app_check.style_findings(tmp_path) if "page frame" in x]
    assert len(frame) == 1 and "Team.jsx" in frame[0], frame


def test_a_busy_service_is_told_apart_from_a_lasting_error(tmp_path):
    from coding_engine import validation as V
    busy = {"subtype": "success", "is_error": True, "result": "API Error: 529 Freepi upstream failed (HTTP 503): The "
            "service is busy right now; retry in a few seconds. This is a server-side issue, usually temporary"}
    assert V.busy_error(busy)
    for text in ("API Error: 402 billing or usage limit", "API Error: 429 free-models-per-day limit reached",
                 "API Error: 401 rejected the credentials"):
        assert not V.busy_error({**busy, "result": text}), text
    assert not V.busy_error({"subtype": "success", "is_error": False, "result": "handled 503 answers"})
    none = {"created": [], "modified": [], "deleted": []}
    why = V.validate(str(tmp_path), "Write code", busy, 0, none, [], [])["reasons"][0]
    assert "busy right now" in why and "'success'" not in why


def test_database_files_and_glob_deliverables(tmp_path):
    from coding_engine import validation as V
    for p in (".pgdata/PG_VERSION", ".pgdata/base/1/112", "server/app.test.js", "package.json"):
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_text("test('x', () => { check(); });\n" * 5)
    assert sorted(V.snapshot(str(tmp_path))) == ["package.json", "server/app.test.js"]
    item = {"kind": "file", "name": "tests", "path": "server/**/*.test.js", "why": ""}
    assert not [m for m in C.check(tmp_path, [item]) if "test.js" in m]
    (tmp_path / "server/app.test.js").unlink()
    assert [m for m in C.check(tmp_path, [item]) if "missing file" in m]
