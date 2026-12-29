"""Tests for POST /translate/document/stream, with a real PDF and a fake model."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import fitz
import httpx
import pytest

import main
from dependencies import get_state


def _pdf(*pages: str) -> bytes:
    doc = fitz.open()
    for text in pages:
        doc.new_page().insert_text((72, 100), text)
    return doc.tobytes()


class FakeModel:
    """Answers in capitals. Stops short of the end for a text with `cut`."""

    def __init__(self) -> None:
        self.inputs: list[str] = []
        self.responses = SimpleNamespace(create=self._create)

    async def _create(self, *, input: str, **_) -> SimpleNamespace:
        text = input.rsplit("\n", 1)[-1]
        self.inputs.append(text)
        return SimpleNamespace(
            output_text=text.upper(),
            status="incomplete" if "cut" in text else "completed",
        )


@pytest.fixture
def model():
    fake = FakeModel()
    lid = SimpleNamespace(
        predict=lambda texts, k: (
            [["__label__fr"] for _ in texts],
            [[0.99]] * len(texts),
        )
    )
    main.app.dependency_overrides[get_state] = lambda: SimpleNamespace(
        translation_model=fake, lid_model=lid, vision_model_available=False
    )
    yield fake
    main.app.dependency_overrides.clear()


async def _post(pdf: bytes, path: str = "/translate/document/stream", target="es"):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as client:
        return await client.post(
            path,
            files={"file": ("a.pdf", pdf, "application/pdf")},
            data={"target_language_code": target},
        )


def _events(response: httpx.Response) -> list[dict]:
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return [
        json.loads(event.removeprefix("data: "))
        for event in response.text.split("\n\n")
        if event
    ]


async def test_each_page_arrives_and_the_end_equals_the_plain_reply(model):
    pdf = _pdf("un deux", "", "trois")
    first, *pages, last = _events(await _post(pdf))
    assert first == {"pages": 3, "source": {"code": "fr", "detected": True}}
    assert pages == [
        {"page": 1, "text": "UN DEUX\n"},
        {"page": 3, "text": "TROIS\n"},
    ]
    assert last.pop("done") is True
    assert last == (await _post(pdf, "/translate/document")).json()


async def test_a_page_cut_off_by_the_model_is_not_done(model):
    pdf = _pdf("un", "cut deux", "trois")
    *_, page, last = _events(await _post(pdf))
    assert page == {"page": 1, "text": "UN\n"}
    assert last["incomplete"] is True
    assert "trois" not in model.inputs

    assert (await _post(pdf, "/translate/document")).status_code == 502


@pytest.mark.parametrize("path", ["/translate/document", "/translate/document/stream"])
async def test_a_wrong_language_is_refused_without_repeating_it(model, path):
    response = await _post(_pdf("un"), path, target="Zanzibar 7431")
    assert response.status_code == 400
    assert response.json() == {"detail": "Unsupported target language code."}
    assert model.inputs == []
