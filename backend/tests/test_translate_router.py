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
import pytesseract
import pytest
from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError

import config
import main
from routers import translate as router
from utils.language import LanguageCode, detect_language, guess_language
from utils.llm import IncompleteAnswerError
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

    def test_unclear_text_is_not_called_detected(self):
        model = MagicMock()
        model.predict.return_value = ([["__label__fr", "__label__es"]], [[0.4, 0.3]])
        assert guess_language(model, ["ok"]) is None
        assert detect_language(model, ["ok"], LanguageCode.de) == LanguageCode.de

    def test_masks_do_not_count_for_detection(self):
        model = MagicMock(wraps=FakeFastText())
        assert guess_language(model, ["[PERSON_NAME] est là", "[EMAIL] ****"]) == "fr"
        model.predict.assert_called_once_with(["est là"], k=3)
        assert guess_language(model, ["[EMAIL]", " \n"]) is None

    async def test_multiline_text_is_translated(self, state):
        body = router.TranslationRequest(
            contents=["Bonjour\ntout le monde"], targetLanguageCode="en"
        )
        result = await router.translate(body, state, LanguageCode.en)
        assert result == ["TRANSLATED\n"]
        # The LLM still gets the original line breaks
        sent = state.translation_model.responses.create.call_args.kwargs["input"]
        assert sent.endswith("Bonjour\ntout le monde")


    async def test_cut_off_translation_is_an_error(self, state):
        state.translation_model.responses.create.return_value = SimpleNamespace(
            output_text="TRANS", status="incomplete"
        )
        body = router.TranslationRequest(contents=["Bonjour"], targetLanguageCode="en")
        with pytest.raises(IncompleteAnswerError):
            await router.translate(body, state, LanguageCode.en)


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
        assert "nope" not in exc.value.detail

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


    async def test_printed_text_tells_its_language(self, state):
        used = []

        def ocr(uri, lang):
            used.append(lang)
            return "Où est la gare" if lang == "fr" else "Ou est la gare"

        body = router.ImageTranslationRequest(
            image=_data_uri(Image.new("RGB", (20, 10)), "PNG"), targetLanguageCode="es"
        )
        with patch.object(router, "extract_text_ocr_from_data_uri", ocr):
            reply = await router.translate_image(body, state, LanguageCode.en)

        assert used == ["en", "fr"]
        assert reply.headers["x-detected-language"] == "fr"
        sent = state.translation_model.responses.create.call_args.kwargs["input"]
        assert "French (fr)" in sent
        assert sent.endswith("Où est la gare")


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


class TestStartup:
    @staticmethod
    async def _start(post) -> tuple[bool, list[str]]:
        """Run startup and shutdown against a fake Ollama.

        Returns whether the vision model counts as loaded, and which models
        were unloaded at the end.
        """
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=post)

        with (
            patch.object(main.fasttext, "load_model", return_value=FakeFastText()),
            patch.object(main.httpx, "AsyncClient", return_value=client),
            patch.object(main, "create_client", return_value=AsyncMock()),
            patch.object(main, "_get_system_memory_gb", return_value=64.0),
        ):
            async with main.main(main.app) as app_state:
                available = app_state["data"].vision_model_available

        bodies = [call.kwargs["json"] for call in client.post.call_args_list]
        return available, [b["model"] for b in bodies if b.get("keep_alive") == 0]

    @staticmethod
    def _ollama(failing: str = ""):
        """An Ollama that has every model but fails to load `failing`."""

        def post(url, json, timeout):
            if url.endswith("/api/show"):
                code, body = 200, {"size": 17 * 1024**3}
            else:
                code, body = (500 if json["model"] == failing else 200), {}
            return httpx.Response(code, json=body, request=httpx.Request("POST", url))

        return post

    async def test_starts_while_ollama_is_down(self):
        available, _ = await self._start(httpx.ConnectError("refused"))
        assert available is False

    async def test_vision_model_loads(self):
        available, unloaded = await self._start(self._ollama())
        assert available is True
        assert unloaded == [config.LLM_MODEL, config.LLM_MODEL_VISION]

    async def test_vision_model_that_fails_to_load_is_not_used(self):
        """Ollama answers 500, for example when it runs out of memory."""
        available, unloaded = await self._start(self._ollama(config.LLM_MODEL_VISION))
        assert available is False
        assert unloaded == [config.LLM_MODEL]

    async def test_starts_when_the_main_model_fails_to_load(self):
        available, _ = await self._start(self._ollama(config.LLM_MODEL))
        assert available is True
