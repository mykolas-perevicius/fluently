"""Tests for POST /translate/stream, with a model whose stream is scripted."""

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import httpx
import openai
import pytest

import main
from dependencies import get_state

SECRET = "Zanzibar 7431"
MODEL_REQUEST = httpx.Request("POST", "http://localhost:11434/v1/responses")
DONE = SimpleNamespace(type="response.completed")
HANG = object()


class FakeStream:
    """Stands in for openai.AsyncStream: sends its script, and notes when closed."""

    def __init__(self, script: list) -> None:
        self.script = script
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_) -> None:
        self.closed = True

    async def __aiter__(self) -> AsyncIterator[SimpleNamespace]:
        for step in self.script:
            if step is HANG:
                await asyncio.Event().wait()
            elif isinstance(step, Exception):
                raise step
            elif isinstance(step, str):
                yield SimpleNamespace(type="response.output_text.delta", delta=step)
            else:
                yield step


class FakeModel:
    """Answers each call with the next script. Records its inputs and streams."""

    def __init__(self, *scripts: list | Exception) -> None:
        self.scripts = list(scripts)
        self.inputs: list[str] = []
        self.streams: list[FakeStream] = []
        self.responses = SimpleNamespace(create=self._create)

    async def _create(self, *, input: str, stream: bool, **_) -> FakeStream:
        assert stream
        # One text at a time: the one before has to be finished
        assert all(s.closed for s in self.streams)
        self.inputs.append(input)
        script = self.scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        self.streams.append(FakeStream(script))
        return self.streams[-1]


@pytest.fixture
def use_model():
    def use(model: FakeModel) -> FakeModel:
        lid = SimpleNamespace(
            predict=lambda texts, k: (
                [["__label__fr"] for _ in texts],
                [[0.99] for _ in texts],
            )
        )
        main.app.dependency_overrides[get_state] = lambda: SimpleNamespace(
            translation_model=model, lid_model=lid, vision_model_available=False
        )
        return model

    yield use
    main.app.dependency_overrides.clear()


async def _stream(contents: list[str]) -> list[dict]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/translate/stream", json={"contents": contents, "targetLanguageCode": "en"}
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    *events, end = response.text.split("\n\n")
    assert end == ""
    first, *rest = [json.loads(event.removeprefix("data: ")) for event in events]
    assert first == {"source": {"code": "fr", "detected": True}}
    return rest


async def test_a_given_source_language_is_not_called_detected(use_model):
    use_model(FakeModel(["Hello", DONE]))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/translate/stream",
            json={
                "contents": ["Bonjour"],
                "sourceLanguageCode": "fr",
                "targetLanguageCode": "en",
            },
        )
    assert "source" not in response.text


async def test_pieces_arrive_in_order(use_model):
    model = use_model(
        FakeModel(
            [SimpleNamespace(type="response.created"), "Hel", "lo\n\n", "you ", DONE],
            ["¿Bye", "?", DONE],
        )
    )
    assert await _stream(["Bonjour", "Salut"]) == [
        {"index": 0, "delta": "Hel"},
        {"index": 0, "delta": "lo\n\n"},
        {"index": 0, "delta": "you "},
        {"index": 1, "delta": "¿Bye"},
        {"index": 1, "delta": "?"},
        {"done": True},
    ]
    assert model.inputs[0].endswith("\n\nBonjour")
    assert "French (fr) to English (en)" in model.inputs[0]
    assert model.inputs[1].endswith("\n\nSalut")


@pytest.mark.parametrize(
    "error, hint",
    [
        (openai.APIError(SECRET, MODEL_REQUEST, body=None), "reported an error"),
        (httpx.ReadError(SECRET), "reported an error"),
        (None, "reported an error"),  # Stops without saying it is complete
    ],
    ids=["model error", "connection lost", "cut short"],
)
async def test_failure_midway(use_model, caplog, error, hint):
    caplog.set_level(logging.DEBUG)
    script = ["Hel"] if error is None else ["Hel", error]
    model = use_model(FakeModel(script, ["never", DONE]))

    events = await _stream([SECRET, "Salut"])
    assert events[0] == {"index": 0, "delta": "Hel"}
    assert hint in events[1]["error"]
    assert len(events) == 2, "nothing follows an error"

    assert len(model.inputs) == 1
    assert model.streams[0].closed
    assert "Model call failed" in caplog.text
    assert SECRET not in caplog.text + json.dumps(events)


async def test_answer_cut_off_by_a_limit_is_not_reported_as_done(use_model):
    cut_off = SimpleNamespace(type="response.incomplete")
    model = use_model(FakeModel(["Hel", cut_off], ["never", DONE]))
    events = await _stream(["Bonjour", "Salut"])
    assert events[0] == {"index": 0, "delta": "Hel"}
    assert events[1]["incomplete"] is True
    assert "missing" in events[1]["error"]
    assert len(events) == 2
    assert len(model.inputs) == 1


async def test_model_down(use_model):
    use_model(FakeModel(openai.APIConnectionError(request=MODEL_REQUEST)))
    [event] = await _stream(["Bonjour"])
    assert "Ollama" in event["error"]


async def test_success_logs_no_text(use_model, caplog):
    caplog.set_level(logging.DEBUG)
    use_model(FakeModel([f"EN {SECRET}", DONE]))
    assert len(await _stream([SECRET])) == 2
    assert SECRET not in caplog.text


@pytest.mark.parametrize("script", [["Hel", HANG], [HANG]], ids=["midway", "waiting"])
async def test_client_going_away_stops_the_model(use_model, caplog, script):
    model = use_model(FakeModel(script, ["never", DONE]))
    body = json.dumps({"contents": ["Bonjour", "Salut"], "targetLanguageCode": "en"})
    requests = iter([{"type": "http.request", "body": body.encode()}])

    async def receive() -> dict:
        if request := next(requests, None):
            return request
        # Leave once the model is at work
        while not model.streams:
            await asyncio.sleep(0)
        await asyncio.sleep(0.01)
        return {"type": "http.disconnect"}

    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/translate/stream",
        "raw_path": b"/translate/stream",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
        "state": {},
    }
    await asyncio.wait_for(main.app(scope, receive, send), timeout=5)

    assert model.streams[0].closed
    assert len(model.inputs) == 1, "the second text is not started"
    body = b"".join(m.get("body", b"") for m in sent)
    assert (b'"Hel"' in body) == (script[0] == "Hel")
    assert b"error" not in body
    assert "failed" not in caplog.text
