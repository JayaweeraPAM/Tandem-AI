import requests
from typing import List
from config import OLLAMA_URL, NUM_CTX

TAGS_URL = OLLAMA_URL.replace("/api/generate", "/api/tags")


def fetch_ollama_models_sync(timeout: int = 2) -> List[str]:
    try:
        r = requests.get(TAGS_URL, timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            models = [m["name"] for m in data.get("models", []) if m.get("name")]
            if models:
                return models
    except Exception:
        pass
    return []


def call_ollama(model: str, prompt: str, timeout: int = 120,
                temperature: float = None) -> dict:
    """Call Ollama and normalise the reply.

    Reasoning models return their scratchpad in a separate 'thinking' field and
    the real answer in 'response'. When a generation is exhausted mid-reasoning
    'response' comes back empty, which the agent loop treats as a protocol
    failure and retries -- so keep both fields available to the caller.
    """
    options = {"num_ctx": NUM_CTX}
    if temperature is not None:
        options["temperature"] = temperature
    payload = {"model": model, "prompt": prompt, "stream": False, "options": options}
    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=timeout)
        if r.status_code != 200:
            return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
        data = r.json()
        if not isinstance(data, dict):
            return {"error": f"Unexpected response type: {type(data).__name__}"}
        return data
    except requests.exceptions.Timeout:
        return {"error": f"Request to Ollama timed out after {timeout}s"}
    except ValueError as e:
        return {"error": f"Invalid JSON from Ollama: {e}"}
    except Exception as e:
        return {"error": str(e)}
