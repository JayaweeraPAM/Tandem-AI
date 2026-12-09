"""Backend for the Agents panel: model metadata, detected VRAM, agent fields, small UI prefs.
Run: python -m pytest tests/test_agents_backend.py  (or python tests/test_agents_backend.py)"""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm  # noqa: E402
import providers  # noqa: E402
import settings  # noqa: E402
import webbridge  # noqa: E402


def _openai(items):
    cfg = providers.ProviderConfig(id="x", name="X", kind="openai", base_url="http://127.0.0.1:1/v1", local=True, needs_key=False)
    p = providers.OpenAICompatProvider(cfg, "")
    p._request = lambda *a, **k: None
    p._json = lambda r: {"data": items}
    return p


def test_model_info_free_and_context():
    i = providers._model_info("a/b:free", 131072, "0", "0")
    assert i["free"] and i["context"] == 131072 and i["price_in"] == 0.0
    i = providers._model_info("a/b", None, "0.0000002", "0.0000008")
    assert not i["free"] and i["price_out"] == 8e-7
    assert providers._model_info("plain")["context"] is None


def test_openai_models_info_reads_openrouter_and_llamacpp_fields():
    p = _openai([
        {"id": "openrouter/x:free", "context_length": 65536, "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "models/gguf-7b", "meta": {"n_ctx_train": 32768, "size": 4.7e9}},
        {"id": "vllm-model", "max_model_len": 8192},
    ])
    info = {m["id"]: m for m in p.list_models_info()}
    assert info["openrouter/x:free"]["free"] and info["openrouter/x:free"]["context"] == 65536
    assert info["gguf-7b"]["context"] == 32768 and info["gguf-7b"]["size_gb"] == 4.7      # "models/" prefix removed like list_models
    assert info["vllm-model"]["context"] == 8192


def test_base_provider_falls_back_to_ids():
    cfg = providers.ProviderConfig(id="y", name="Y", kind="openai", base_url="http://127.0.0.1:1", local=True, needs_key=False)

    class P(providers.LLMProvider):
        def list_models(self, timeout=10):
            return ["a", "b"]
    assert [m["id"] for m in P(cfg, "").list_models_info()] == ["a", "b"]


def test_models_info_falls_back_to_cache_with_error(monkeypatch=None):
    api = webbridge.Api(workspace=tmp)
    settings.get().cache_models("llamacpp", ["cached-model"])

    def boom(pid):
        raise RuntimeError("Connection refused")
    real = llm.fetch_models_info
    llm.fetch_models_info = boom
    try:
        r = api.models_info("llamacpp")
    finally:
        llm.fetch_models_info = real
    assert r["ok"] is False and "refused" in r["error"].lower()
    assert [m["id"] for m in r["models"]] == ["cached-model"]
    assert api.models_info("nope")["ok"] is False


def test_prefs_are_whitelisted_and_hidden_from_settings():
    api = webbridge.Api(workspace=tmp)
    assert api.pref_set("model_recents", '["ollama|a"]')["ok"]
    assert api.pref_get("model_recents") == '["ollama|a"]'
    assert api.pref_set("evil", "x") == {"ok": False} and api.pref_get("evil") == ""
    assert api.pref_set("fit_dismissed", "x" * 30000) == {"ok": False}
    assert not any(k.startswith("pref_") for k in api.settings_get()["ui"])


def test_agents_carry_what_the_panel_needs():
    api = webbridge.Api(workspace=tmp)
    api.vram_gb = staticmethod(lambda: 8.0)
    ag = api.agents()
    assert [a["role"] for a in ag] == ["planner", "coder", "reviewer"]
    for a in ag:
        for k in ("local", "kind", "loaded", "num_ctx", "vram_gb", "reasoning", "warning", "online"):
            assert k in a, k
    assert all(a["vram_gb"] == 8.0 for a in ag)
    assert {"id", "name", "local", "kind"} <= set(api.providers()[0])


def test_perf_reports_vram_total():
    p = webbridge.Api(workspace=tmp).perf()
    assert "vram_total_gb" in p and (p["vram_total_gb"] is None or p["vram_total_gb"] > 0)


def _engine(backend, provider="llamacpp", host="192.168.9.9", port=9931, model="m1"):
    settings.get().set_coding_engine(backend=backend, upstream={"provider": provider, "host": host, "port": port,
                                                                "scheme": "http", "path": "/v1", "model": model})


def test_coder_is_the_engine_upstream_when_claude_code_is_selected():
    api = webbridge.Api(workspace=tmp)
    _engine("claude_code", model="Qwen3-Coder-Next-80B")
    coder = next(a for a in api.agents() if a["role"] == "coder")
    assert coder["provider"] == "llamacpp" and coder["model"] == "Qwen3-Coder-Next-80B"
    assert coder["engine_upstream"] and coder["upstream_url"] == "http://192.168.9.9:9931/v1"
    planner = next(a for a in api.agents() if a["role"] == "planner")
    assert not planner["engine_upstream"]
    _engine("builtin")                                   # built-in agent: the Coder role is its own setting again
    assert not next(a for a in api.agents() if a["role"] == "coder")["engine_upstream"]


def test_setting_the_coder_moves_the_upstream():
    api = webbridge.Api(workspace=tmp)
    _engine("claude_code")
    # same provider: only the model changes, the hand-edited host/port stay
    r = api.set_role("coder", "llamacpp", "other-model")
    up = settings.get().coding_engine()["upstream"]
    assert r["ok"] and up["model"] == "other-model" and up["host"] == "192.168.9.9" and up["port"] == 9931
    # another provider: host/port/scheme come from that provider's configured base URL
    settings.get().set_provider("openrouter", enabled=True)
    r = api.set_role("coder", "openrouter", "qwen/qwen3-coder:free")
    up = settings.get().coding_engine()["upstream"]
    assert r["ok"] and up["provider"] == "openrouter" and up["host"] == "openrouter.ai" and up["scheme"] == "https"
    assert up["model"] == "qwen/qwen3-coder:free" and up["path"] == "/api/v1"
    assert settings.get().role("coder")["model"] == "qwen/qwen3-coder:free"        # the built-in role follows too
    # with the built-in agent selected the upstream is left alone
    _engine("builtin", provider="llamacpp", model="keep")
    api.set_role("coder", "openrouter", "x/y:free")
    assert settings.get().coding_engine()["upstream"]["model"] == "keep"


def test_engine_change_pushes_agents_event():
    api = webbridge.Api(workspace=tmp)
    api.events_q.drain()
    r = api.engine_set({"upstream": {"model": "pushed"}})
    assert r["ok"]
    kinds = [e["type"] for e in api.events_q.drain()]
    assert "agents" in kinds


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("agents backend tests passed")
