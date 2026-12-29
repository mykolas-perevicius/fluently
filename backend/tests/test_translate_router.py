"""
Tests for the translate router (routers/translate).

Calls the endpoint functions directly with a mocked LLM client and FastText
model, so no external services are required.
"""

import base64
import io
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import httpx
import openai
import pytest
import pytesseract
from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError

import main
from dependencies import get_state
from routers import translate as router
from utils.language import LanguageCode, detect_language
from utils.ocr import extract_text_ocr
from utils.pdf_layout import BlockType, DocumentLayout, LayoutBlock, TextSpan


class FakeFastText:
    """Mimics fasttext's predict(), including its refusal of newlines."""

    def predict(self, texts, k=1):
        for text in texts:
            if "\n" in text:
                raise ValueError("predict processes one line at a time (remove '\\n')")
        return [["__label__fr"] for _ in texts], [[0.99] for _ in texts]


@pytest.fixture
def state():
    client = MagicMock()
    client.responses.create = AsyncMock(
        return_value=SimpleNamespace(output_text="TRANSLATED\n")
    )
    return SimpleNamespace(
        translation_model=client,
        lid_model=FakeFastText(),
        vision_model_available=False,
    )


def _upload(content: bytes = b"%PDF-1.7", content_type: str = "application/pdf"):
    stream = io.BytesIO(content)

    async def read(size: int = -1) -> bytes:
        return stream.read(size)

    return SimpleNamespace(content_type=content_type, filename="a.pdf", read=read)


async def _translate_document(state, target="es", source=None, upload=None):
    return await router.translate_document(
        file=upload or _upload(),
        target_language_code=target,
        source_language_code=source,
        state=state,
        default_language=LanguageCode.en,
    )


def _paragraph(text: str, *, bold: bool = False) -> LayoutBlock:
    return LayoutBlock(
        block_type=BlockType.PARAGRAPH,
        text=text,
        spans=[TextSpan(text, "Helvetica", 12.0, is_bold=bold, is_italic=False)],
        bbox=(72.0, 100.0, 500.0, 120.0),
        page_number=1,
    )


class TestText:
    def test_detection_accepts_newlines(self):
        detected = detect_language(FakeFastText(), ["Bonjour\ntout le monde\n"])
        assert detected == LanguageCode.fr

    async def test_multiline_text_is_translated(self, state):
        body = router.TranslationRequest(
            contents=["Bonjour\ntout le monde"], targetLanguageCode="en"
        )
        result = await router.translate(body, state, LanguageCode.en)
        assert result == ["TRANSLATED\n"]
        # The LLM still gets the original line breaks
        sent = state.translation_model.responses.create.call_args.kwargs["input"]
        assert sent.endswith("Bonjour\ntout le monde")


class TestDocument:
    async def test_every_format_holds_the_translation(self, state):
        layout = DocumentLayout(
            blocks=[_paragraph("Original one"), _paragraph("Original two", bold=True)],
            page_count=1,
        )
        with patch.object(router, "extract_layout", return_value=layout):
            result = await _translate_document(state)

        for rendered in (result.plaintext, result.markdown, result.latex):
            assert rendered.count("TRANSLATED") == 2
            assert "Original" not in rendered
        assert "**TRANSLATED**" in result.markdown
        assert r"\textbf{TRANSLATED}" in result.latex

    @pytest.mark.parametrize("codes", [{"target": "xx-nope"}, {"source": "nope"}])
    async def test_unknown_language_is_400(self, state, codes):
        with pytest.raises(HTTPException) as exc:
            await _translate_document(state, **codes)
        assert exc.value.status_code == 400

    @pytest.mark.parametrize(
        "error", [RuntimeError("Failed to open stream"), ValueError("encrypted")]
    )
    async def test_unreadable_pdf_is_400(self, state, error):
        with patch.object(router, "extract_layout", side_effect=error):
            with pytest.raises(HTTPException) as exc:
                await _translate_document(state)
        assert exc.value.status_code == 400

    async def test_oversized_pdf_is_400(self, state):
        with patch.object(router, "MAX_PDF_SIZE", 4):
            with pytest.raises(HTTPException) as exc:
                await _translate_document(state, upload=_upload(b"%PDF-1.7"))
        assert exc.value.status_code == 400
        assert "too large" in exc.value.detail


def _data_uri(img: Image.Image, fmt: str) -> str:
    buffer = io.BytesIO()
    img.save(buffer, format=fmt)
    data = base64.b64encode(buffer.getvalue()).decode()
    return f"data:image/{fmt.lower()};base64,{data}"


class TestImage:
    async def test_corrupt_image_is_422(self, state):
        body = router.ImageTranslationRequest(
            image="data:image/png;base64," + base64.b64encode(b"not a png").decode(),
            targetLanguageCode="es",
        )
        with pytest.raises(HTTPException) as exc:
            await router.translate_image(body, state, LanguageCode.en)
        assert exc.value.status_code == 422

    def test_missing_header_explains_itself(self):
        with pytest.raises(ValidationError, match="Invalid image format"):
            router.ImageTranslationRequest(image="AAAA", targetLanguageCode="es")

    @pytest.mark.parametrize("mode", ["RGB", "RGBA", "P", "L", "LA"])
    @pytest.mark.parametrize("size", [(20, 10), (1600, 40)])
    def test_mime_type_matches_the_bytes(self, mode, size):
        raw = _data_uri(Image.new(mode, size), "PNG").split("base64,")[1]
        uri = router.image_processor.process(base64.b64decode(raw))

        header, data = uri.split(";base64,")
        with Image.open(io.BytesIO(base64.b64decode(data))) as img:
            assert header == f"data:image/{img.format.lower()}"
            assert max(img.size) <= 1024

    async def test_ocr_runs_off_the_event_loop(self, state):
        threads = []

        def ocr(uri, lang):
            threads.append(threading.current_thread())
            return "Bonjour"

        body = router.ImageTranslationRequest(
            image=_data_uri(Image.new("RGB", (20, 10)), "PNG"),
            sourceLanguageCode="fr",
            targetLanguageCode="es",
        )
        with (
            patch.object(router, "extract_text_ocr_from_data_uri", ocr),
            patch.object(
                router, "classify_text_type", return_value=router.TextType.PRINTED
            ),
        ):
            for state.vision_model_available in (False, True):
                await router.translate_image(body, state, LanguageCode.en)

        assert len(threads) == 2
        assert threading.current_thread() not in threads


class TestOCR:
    PNG = base64.b64decode(
        _data_uri(Image.new("RGB", (20, 10)), "PNG").split("base64,")[1]
    )

    def test_missing_language_falls_back_to_english(self):
        used = []

        def image_to_string(img, lang):
            used.append(lang)
            if lang != "eng":
                raise pytesseract.TesseractError(1, f"Failed loading language '{lang}'")
            return " Texte \n"

        with patch.object(pytesseract, "image_to_string", image_to_string):
            assert extract_text_ocr(self.PNG, "fr") == "Texte"
        assert used == ["fra", "eng"]

    def test_english_failure_is_not_hidden(self):
        error = pytesseract.TesseractError(1, "Failed loading language 'eng'")
        with patch.object(pytesseract, "image_to_string", side_effect=error) as ocr:
            with pytest.raises(pytesseract.TesseractError):
                extract_text_ocr(self.PNG, "en")
        assert ocr.call_count == 1


class TestModelDown:
    @pytest.mark.parametrize(
        "error", [openai.APIConnectionError, openai.APITimeoutError]
    )
    async def test_unreachable_model_is_503(self, state, error):
        request = httpx.Request("POST", "http://localhost:11434/v1/responses")
        state.translation_model.responses.create.side_effect = error(request=request)
        main.app.dependency_overrides[get_state] = lambda: state
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/translate/",
                    json={"contents": ["Bonjour"], "targetLanguageCode": "en"},
                )
        finally:
            main.app.dependency_overrides.clear()

        assert response.status_code == 503
        assert "Ollama" in response.json()["detail"]


class TestStartup:
    async def test_starts_while_ollama_is_down(self):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=httpx.ConnectError("refused"))

        with (
            patch.object(main.fasttext, "load_model", return_value=FakeFastText()),
            patch.object(main.httpx, "AsyncClient", return_value=client),
        ):
            async with main.main(main.app) as app_state:
                assert app_state["data"].vision_model_available is False
