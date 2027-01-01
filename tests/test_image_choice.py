"""Left panel > Images: the photo source tried first and the model that checks the photos.
Run: python -m pytest tests/test_image_choice.py"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import images  # noqa: E402
import llm  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402
import vision  # noqa: E402
import webbridge  # noqa: E402


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")       # never the user's own file
    s = settings.Settings()
    monkeypatch.setattr(settings, "get", lambda: s)
    monkeypatch.setattr(secrets_store, "get_key", lambda k: "k" if k == "img_pexels" else "")
    monkeypatch.setattr(secrets_store, "has_key", lambda k: k == "img_pexels")
    vision.forget_capability()
    cls = next(c for c in vars(webbridge).values() if isinstance(c, type) and hasattr(c, "image_settings"))
    yield cls.__new__(cls)
    vision.forget_capability()


def order():
    return [p.pid for p in images.enabled_providers()]


def test_source_goes_first_and_the_others_stay(api):
    assert order() == ["pexels", "openverse", "commons"]
    settings.get().data["images"]["commons"] = {"enabled": False}
    r = api.set_image_source("commons")                       # picking one switches it on
    assert r["ok"] and r["images"]["source"] == "commons" and order() == ["commons", "pexels", "openverse"]
    assert api.set_image_source("unsplash")["needs_key"] and order()[0] == "commons"
    assert not api.set_image_source("nope")["ok"]
    assert api.set_image_source("")["ok"] and order()[0] == "pexels"


def test_photo_check_model(api, tmp_path):
    assert api.image_settings()["check"]["provider"] == ""
    r = api.set_image_check("openrouter", "google/gemma-4-31b-it:free")
    assert r["images"]["check"]["provider_name"] and vision.target() == "openrouter/google/gemma-4-31b-it:free"
    assert "gemma-4-31b" in (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert settings.Settings().data["images"]["vision"]["model"].startswith("google/")     # survives a restart
    api.set_image_check("off", "x")
    assert not vision.configured() and api.test_image_check()["message"] == vision.SKIPPED
    assert not api.set_image_check("nope")["ok"]


def test_only_models_that_read_images(api, monkeypatch):
    info = [{"id": "text", "images": False}, {"id": "see", "images": True}, {"id": "draw", "images": True, "text_out": False}]
    monkeypatch.setattr(llm, "fetch_models_info", lambda pid: info)
    assert [m["id"] for m in api.image_models("openrouter")["models"]] == ["see"]
    monkeypatch.setattr(llm, "fetch_models_info", lambda pid: [{"id": "a", "images": None}])
    r = api.image_models("openrouter")
    assert len(r["models"]) == 1 and not r["filtered"]         # the provider does not say: show them all
