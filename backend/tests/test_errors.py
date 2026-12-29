"""
Tests for error replies (src/errors.py).

What a user submits must not come back in an error, or end up in a log.
"""

import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import httpx
import openai
import pytest

import main
from dependencies import get_state

SECRET = "Zanzibar 7431"
MODEL_REQUEST = httpx.Request("POST", "http://localhost:11434/v1/responses")


def _status_error(code: int) -> openai.APIStatusError:
    # Ollama puts its own words, and at times the prompt, in the message
    return openai.APIStatusError(
        f"Error code: {code} - could not process: {SECRET}",
        response=httpx.Response(code, request=MODEL_REQUEST),
        body={"error": {"message": SECRET}},
    )


async def _post(path: str, model_error: Exception | None = None, **kwargs):
    model = MagicMock()
    model.responses.create = AsyncMock(side_effect=model_error)
    lid = SimpleNamespace(predict=lambda texts, k: ([["__label__fr"]], [[0.99]]))
    main.app.dependency_overrides[get_state] = lambda: SimpleNamespace(
        translation_model=model, lid_model=lid, vision_model_available=False
    )
    try:
        # Raises whatever the app lets through to the server, which would log it
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"
        ) as client:
            return await client.post(path, **kwargs)
    finally:
        main.app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "error, code, hint",
    [
        (openai.APIConnectionError(request=MODEL_REQUEST), 503, "Ollama"),
        (openai.APITimeoutError(request=MODEL_REQUEST), 503, "Ollama"),
        (_status_error(404), 502, "ollama pull"),
        (_status_error(500), 502, "reported an error"),
        (RuntimeError(f"bad token in {SECRET}"), 500, "Something went wrong"),
    ],
    ids=["down", "timeout", "not installed", "model error", "bug"],
)
async def test_failed_translation(caplog, error, code, hint):
    caplog.set_level(logging.DEBUG)
    response = await _post(
        "/translate/",
        error,
        json={"contents": [SECRET], "targetLanguageCode": "en"},
        headers={"Origin": "http://localhost:5173"},
    )

    assert response.status_code == code
    assert hint in response.json()["detail"]
    assert SECRET not in response.text
    # Without this header the browser hides the reply from the page
    assert "access-control-allow-origin" in response.headers

    assert type(error).__name__ in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "path, body",
    [
        ("/translate/", {"contents": SECRET, "targetLanguageCode": "en"}),
        ("/translate/", {"contents": [SECRET * 500], "targetLanguageCode": "en"}),
        ("/translate/", {"contents": [SECRET]}),
        ("/translate/image", {"image": SECRET, "targetLanguageCode": "en"}),
        ("/pii/detect", {"text": [SECRET]}),
        ("/pii/redact", {"text": SECRET, "entities": [{"value": SECRET}]}),
    ],
)
async def test_rejected_input_is_not_sent_back(caplog, path, body):
    caplog.set_level(logging.DEBUG)
    response = await _post(path, json=body)

    assert response.status_code == 422
    assert all(e["msg"] and e["loc"] for e in response.json()["detail"])
    assert SECRET not in response.text
    assert SECRET not in caplog.text
