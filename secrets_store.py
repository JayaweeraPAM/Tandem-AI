"""API keys live only in Windows Credential Manager (via keyring),
service "TandemAI", one entry per provider id. Never written to disk by us."""
from typing import Optional

SERVICE = "TandemAI"


class SecretsUnavailable(RuntimeError):
    pass


def _kr():
    try:
        import keyring
        return keyring
    except Exception as e:
        raise SecretsUnavailable(f"keyring is not available ({e}); run: pip install keyring")


def get_key(provider_id: str) -> str:
    if provider_id == "openrouter":
        # Signed in with OpenRouter (OAuth PKCE, kept under its own service): that account wins over a key pasted
        # in Settings. Signing in is the newer, deliberate choice, and the title bar shows that account's usage; a
        # pasted key from another account kept spending that account's free-model quota instead. Signing out
        # brings the pasted key back.
        try:
            from auth import openrouter_oauth
            signed_in = openrouter_oauth.get_api_key()
        except Exception:
            signed_in = ""
        if signed_in:
            return signed_in
    try:
        return _kr().get_password(SERVICE, provider_id) or ""
    except Exception:
        return ""


def set_key(provider_id: str, key: str) -> None:
    key = (key or "").strip()
    kr = _kr()
    if key:
        kr.set_password(SERVICE, provider_id, key)
    else:
        delete_key(provider_id)
    from redact import refresh
    refresh()


def delete_key(provider_id: str) -> None:
    kr = _kr()
    try:
        kr.delete_password(SERVICE, provider_id)
    except Exception:
        pass  # nothing stored
    from redact import refresh
    refresh()


def has_key(provider_id: str) -> bool:
    return bool(get_key(provider_id))


def all_keys(provider_ids) -> dict:
    return {pid: k for pid in provider_ids if (k := get_key(pid))}
