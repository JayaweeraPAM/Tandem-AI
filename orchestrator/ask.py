"""Model calls for the orchestrator. Every call goes through the scheduler (per-provider limits),
the budget gate, and the existing llm.call_role (retries, backoff, fallback, redaction, Model
Monitor events). JSON answers are validated; a malformed one gets exactly one retry that quotes
the error. Failure is raised, never replaced by a default."""
from __future__ import annotations

import llm
from orchestrator import events
from orchestrator.scheduler import PRIO_NORMAL
from orchestrator.schemas import SchemaError, extract_json
from plan import PlanError

ROLE_FOR = {"cloud": "planner", "local": "coder", "review": "reviewer"}


class ModelFailed(Exception):
    def __init__(self, data: dict = None, reason: str = ""):
        super().__init__(reason or (data or {}).get("error", "model call failed"))
        self.data, self.reason = data or {}, reason


def provider_for(model_role: str) -> str:
    return llm.resolve_role(ROLE_FOR.get(model_role, "coder"))["provider"]


def is_local_provider(pid: str) -> bool:
    cfg = llm.configs().get(pid)
    return bool(cfg and cfg.local)


def call_model(rt, model_role: str, prompt: str, agent: str = "pm", priority: int = PRIO_NORMAL) -> dict:
    """One model call. Returns llm.call_role's dict ({"response", ...} or {"error", ...})."""
    role = ROLE_FOR.get(model_role, "coder")
    pid = llm.resolve_role(role)["provider"]
    rt.budget.gate(agent)

    def fn():
        return llm.call_role(role, prompt, notify=rt.notify, stop=rt.stop, agent=agent)

    data = rt.sched.run(pid, priority, agent, fn, stop=rt.stop,
                        on_wait=lambda reason: events.emit("queued", agent, reason=reason),
                        on_start=lambda: events.emit("unqueued", agent))
    tin, tout = int(data.get("prompt_eval_count") or 0), int(data.get("eval_count") or 0)
    rt.budget.add_call(agent, cloud=not is_local_provider(pid), tokens_in=tin, tokens_out=tout)
    if "error" not in data:
        events.emit("model_call", agent, role=role, provider=data.get("provider", pid),
                    model=data.get("model", ""), tokens_in=tin, tokens_out=tout,
                    duration_ms=data.get("latency_ms", 0))
        try:
            rt.ui._increment_tokens(tout)
        except Exception:
            pass
    return data


def ask_json(rt, model_role: str, prompt: str, parse, agent: str = "pm", priority: int = PRIO_NORMAL):
    """Call the model and parse its JSON with `parse(dict)`. One retry on malformed output."""
    last = ""
    for attempt in (1, 2):
        ask = prompt if attempt == 1 else (
            prompt + f"\n\nYour previous reply was rejected: {last}\n"
                     "Reply again with ONLY the corrected JSON object.")
        data = call_model(rt, model_role, ask, agent, priority)
        if "error" in data:
            raise ModelFailed(data)
        try:
            return parse(extract_json(data.get("response") or ""))
        except (SchemaError, PlanError) as e:
            last = str(e)
            rt.notify(f"{agent}: reply rejected ({last})" + (" - retrying once." if attempt == 1 else "."))
    raise ModelFailed({}, f"{agent} did not return valid JSON after one retry: {last}")
