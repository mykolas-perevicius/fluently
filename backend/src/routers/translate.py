import asyncio
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from itertools import groupby
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import JSONResponse, StreamingResponse
from openai import AsyncOpenAI
from openai.types.responses import (
    ResponseInputImageParam,
    ResponseInputTextParam,
)
from pydantic import Base64Bytes, BaseModel, Field, field_validator

import config
from dependencies import DefaultLanguageDep, State, StateDep
from errors import explain_model_error, log_model_error
from utils.classifier import TextType, classify_text_type
from utils.format_renderers import render_latex, render_markdown, render_plaintext
from utils.image import ImageProcessor
from utils.language import LANGUAGES, LanguageCode, guess_language
from utils.llm import IncompleteAnswerError, answer_text
from utils.ocr import extract_text_ocr_from_data_uri
from utils.pdf_layout import DocumentLayout, LayoutBlock, extract_layout

logger = logging.getLogger("fluently")

router = APIRouter(
    prefix="/translate",
    tags=["translate"],
)

image_processor = ImageProcessor()


class TranslationRequest(BaseModel):
    type TextInput = Annotated[str, Field(min_length=1, max_length=5000)]

    contents: list[TextInput] = Field(
        ...,
        min_length=1,
        max_length=50,
        title="Contents",
        description="A list of text strings to translate.",
        examples=[["Hello world", "How are you?"]],
    )
    sourceLanguageCode: LanguageCode | None = Field(
        None,
        title="Source Language Code",
        description="The ISO 639-1 language code of the source text. If not provided, it will be automatically detected.",
        examples=[LanguageCode.en],
    )
    targetLanguageCode: LanguageCode = Field(
        ...,
        title="Target Language Code",
        description="The ISO 639-1 language code of the target language.",
        examples=[LanguageCode.es, LanguageCode.fr],
    )


def _translation_prompt(source_code: LanguageCode, target_code: LanguageCode) -> str:
    """What to put before a text. Gemma has no system messages, so it's one input."""
    source_lang = LANGUAGES[source_code]
    target_lang = LANGUAGES[target_code]
    return (
        f"You are a professional {source_lang} ({source_code}) to {target_lang} ({target_code}) translator. "
        f"Your goal is to accurately convey the meaning and nuances of the original {source_lang} text, ensuring strict fidelity to the original tone (including slang or profanity), while adhering to {target_lang} grammar and vocabulary.\n"
        f"Produce only the {target_lang} translation, without any additional explanations or commentary. Please translate the following {source_lang} text into {target_lang}:\n"
        "\n\n"
    )


@dataclass
class SourceLanguage:
    code: LanguageCode
    # False if it was requested, or assumed because the text didn't tell
    detected: bool = False


def _source_language(
    requested: LanguageCode | None,
    texts: list[str],
    state: State,
    default_language: LanguageCode,
) -> SourceLanguage:
    if requested:
        return SourceLanguage(requested)
    if guess := guess_language(state.lid_model, texts):
        return SourceLanguage(guess, detected=True)
    return SourceLanguage(default_language)


@router.post(
    "/",
    summary="Translate Text",
    description="Translates a list of text strings from a source language to a target language.",
    response_description="A list of translated strings in the target language.",
    responses={
        200: {
            "description": "Successful translation",
            "content": {
                "application/json": {"example": ["Hola mundo", "¿Cómo estás?"]}
            },
        },
        502: {"description": "The translation model reported an error."},
        503: {"description": "The translation model can't be reached."},
    },
)
async def translate(
    body: TranslationRequest, state: StateDep, default_language: DefaultLanguageDep
) -> list[str]:
    source = _source_language(
        body.sourceLanguageCode, body.contents, state, default_language
    )
    prompt = _translation_prompt(source.code, body.targetLanguageCode)

    responses = await asyncio.gather(
        *(
            [
                state.translation_model.responses.create(
                    model=config.LLM_MODEL,
                    input=prompt + text,
                    top_p=0.9,  # Maintain focus on the most relevant translations
                    temperature=0.1,  # Force deterministic output
                )
                for text in body.contents
            ]
        )
    )

    return [answer_text(r) for r in responses]


class UnfinishedStreamError(Exception):
    """The model's stream ended without saying that it was complete."""


def _event(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data)}\n\n"


async def _send_events(events: AsyncGenerator[dict[str, Any]]) -> AsyncIterator[str]:
    """Send events, then say that they are complete, or why they aren't.

    The reply has begun by the time the model is called, because only then is a
    client that goes away noticed. A failure is therefore an event too.
    """
    try:
        async with aclosing(events):
            async for event in events:
                yield _event(event)
    except Exception as exc:
        log_model_error(exc)
        failure: dict[str, Any] = {"error": explain_model_error(exc)[1]}
        if isinstance(exc, IncompleteAnswerError):
            # What has arrived is good, and asking again would end the same way
            failure["incomplete"] = True
        yield _event(failure)


def _event_stream(events: AsyncGenerator[dict[str, Any]]) -> StreamingResponse:
    return StreamingResponse(
        _send_events(events),
        media_type="text/event-stream",
        # The second keeps nginx from collecting the reply before passing it on
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _translate_in_pieces(
    client: AsyncOpenAI, prompt: str, texts: list[str], source: SourceLanguage | None
) -> AsyncGenerator[dict[str, Any]]:
    """Translate texts one after another, passing on each piece as it arrives."""
    if source:
        yield {"source": {"code": source.code, "detected": source.detected}}
    for index, text in enumerate(texts):
        finished = False
        # When the client goes away this is cancelled. Leaving the block
        # closes the connection, which makes Ollama stop generating.
        async with await client.responses.create(
            model=config.LLM_MODEL,
            input=prompt + text,
            top_p=0.9,
            temperature=0.1,
            stream=True,
        ) as stream:
            async for event in stream:
                if event.type == "response.output_text.delta":
                    yield {"index": index, "delta": event.delta}
                elif event.type == "response.incomplete":
                    raise IncompleteAnswerError
                elif event.type == "response.completed":
                    finished = True
        if not finished:
            raise UnfinishedStreamError
    yield {"done": True}


@router.post(
    "/stream",
    summary="Translate Text as a Stream",
    description="Takes the same body as `/translate/` and sends the translation as server-sent events while the model writes it. "
    'Each event is JSON. If no source language was given, the first is `{"source": {"code": "fr", "detected": true}}`; `detected` is false if the text did not tell. Then comes `{"index": 0, "delta": "Hola"}` for a piece of the translation of `contents[0]`, and so on. The last is `{"done": true}`, or `{"error": "..."}` if the model failed. It has `"incomplete": true` if the model stopped before the end. '
    "Close the connection to cancel.",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def translate_stream(
    body: TranslationRequest, state: StateDep, default_language: DefaultLanguageDep
) -> StreamingResponse:
    source = _source_language(
        body.sourceLanguageCode, body.contents, state, default_language
    )
    prompt = _translation_prompt(source.code, body.targetLanguageCode)
    return _event_stream(
        _translate_in_pieces(
            state.translation_model,
            prompt,
            body.contents,
            None if body.sourceLanguageCode else source,
        )
    )


class InvalidImageFormatError(ValueError):
    msg = "Invalid image format. Must be a base64 string with a valid header (e.g., data:image/png;base64,...)."


class UnsupportedImageTypeError(ValueError):
    msg = "Unsupported image type. Allowed types are image/jpeg, image/png, and image/webp."


class ImageTranslationRequest(BaseModel):
    image: Base64Bytes = Field(
        ...,
        title="Image Data",
        description="Base64 encoded image data containing text to translate. Max size 5MB.",
        examples=[
            "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        ],
        json_schema_extra={
            "contentEncoding": "base64",
            "anyOf": [
                {"contentMediaType": "image/png"},
                {"contentMediaType": "image/jpeg"},
            ],
        },
    )  # Base64-encoded image data

    @field_validator("image", mode="before")
    @classmethod
    def strip_header(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise InvalidImageFormatError(InvalidImageFormatError.msg)

        if "base64," in v:
            header, data = v.split("base64,", 1)
            allowed_types = ["image/jpeg", "image/png", "image/webp"]
            if not any(ctype in header for ctype in allowed_types):
                raise UnsupportedImageTypeError(UnsupportedImageTypeError.msg)
            return data

        raise InvalidImageFormatError(InvalidImageFormatError.msg)

    sourceLanguageCode: LanguageCode | None = Field(
        None,
        title="Source Language Code",
        description="The ISO 639-1 language code of the text in the image. If not provided, it will be automatically detected or default to English.",
        examples=[LanguageCode.en],
    )
    targetLanguageCode: LanguageCode = Field(
        ...,
        title="Target Language Code",
        description="The ISO 639-1 language code to translate the text into.",
        examples=[LanguageCode.es],
    )


def _image_reply(
    text: str, text_type: TextType, source: SourceLanguage | None = None
) -> JSONResponse:
    headers = {"X-Text-Type": text_type.value}
    if source and source.detected:
        headers["X-Detected-Language"] = source.code
    return JSONResponse(content=text, headers=headers)


async def _read_printed_text(
    image_data_uri: str,
    requested: LanguageCode | None,
    state: State,
    default_language: LanguageCode,
) -> tuple[str, SourceLanguage]:
    """Run OCR, and find out which language the text is in."""

    async def read(language: LanguageCode) -> str:
        return await asyncio.to_thread(
            extract_text_ocr_from_data_uri, image_data_uri, lang=str(language)
        )

    text = await read(requested or default_language)
    source = _source_language(requested, [text], state, default_language)
    if source.detected and source.code != default_language:
        # OCR gets accents right only when it knows the language
        text = await read(source.code) or text
    return text, source


@router.post(
    "/image",
    summary="Translate Image Text",
    description="Extracts and translates text from an image using OCR for printed text or vision model for handwritten text.",
    response_description="The translated text from the image.",
    responses={
        400: {"description": "Unsupported source or target language code."},
        422: {"description": "Invalid image format or encoding."},
        502: {"description": "The translation model reported an error."},
        503: {"description": "The translation model can't be reached."},
    },
)
async def translate_image(
    body: ImageTranslationRequest, state: StateDep, default_language: DefaultLanguageDep
) -> JSONResponse:
    target_code = body.targetLanguageCode
    target_lang = LANGUAGES.get(target_code)

    source_code = body.sourceLanguageCode or default_language
    source_lang = LANGUAGES.get(LanguageCode(source_code))

    if not source_lang:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported source language code.",
        )

    if not target_lang:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported target language code.",
        )

    try:
        image_data_uri = image_processor.process(body.image)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        ) from e

    # If vision model is NOT available, skip classification entirely
    # and always use OCR + 12b pipeline
    if not state.vision_model_available:
        extracted_text, source = await _read_printed_text(
            image_data_uri, body.sourceLanguageCode, state, default_language
        )

        if not extracted_text.strip():
            # OCR found nothing — use 12b vision as last resort
            response = await state.translation_model.responses.create(
                model=config.LLM_MODEL,
                input=[
                    {
                        "role": "user",
                        "content": [
                            ResponseInputTextParam(
                                type="input_text",
                                text=(
                                    f"Read the text in this image and translate it into {target_lang}. "
                                    f"Produce only the {target_lang} translation, no explanations.\n\n\n"
                                ),
                            ),
                            ResponseInputImageParam(
                                type="input_image",
                                detail="auto",
                                image_url=image_data_uri,
                            ),
                        ],
                    }
                ],
            )
            return _image_reply(answer_text(response), TextType.PRINTED)

        response = await state.translation_model.responses.create(
            model=config.LLM_MODEL,
            input=_translation_prompt(source.code, target_code) + extracted_text,
            top_p=0.9,
            temperature=0.1,
        )
        return _image_reply(answer_text(response), TextType.PRINTED, source)

    # ── Full dual-pipeline (vision model available) ────────────────────

    # Step 1: Classify text type (printed vs handwritten)
    text_type = await classify_text_type(image_data_uri, state.translation_model)

    if text_type in (TextType.PRINTED, TextType.MIXED):
        # Printed/Mixed pipeline: Tesseract OCR → 12b text translation
        extracted_text, source = await _read_printed_text(
            image_data_uri, body.sourceLanguageCode, state, default_language
        )

        if not extracted_text.strip():
            # Fallback to vision model if OCR finds nothing
            text_type = TextType.HANDWRITTEN
        else:
            response = await state.translation_model.responses.create(
                model=config.LLM_MODEL,
                input=_translation_prompt(source.code, target_code) + extracted_text,
                top_p=0.9,
                temperature=0.1,
            )

            return _image_reply(answer_text(response), text_type, source)

    # Handwritten pipeline: 27b vision model translates directly
    prompt = (
        f"Please carefully read the handwritten "
        f"{source_lang} text in this image and "
        f"translate it into {target_lang}. "
        f"The text may be hard to read due to "
        f"handwriting style. Do your best. "
        f"Produce only the {target_lang} "
        f"translation, no explanations.\n\n\n"
    )

    response = await state.translation_model.responses.create(
        model=config.LLM_MODEL_VISION,
        input=[
            {
                "role": "user",
                "content": [
                    ResponseInputTextParam(type="input_text", text=prompt),
                    ResponseInputImageParam(
                        type="input_image",
                        detail="auto",
                        image_url=image_data_uri,
                    ),
                ],
            }
        ],
    )

    return _image_reply(answer_text(response), TextType.HANDWRITTEN)


# ── Document translation with formatting ───────────────────────────

MAX_PDF_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_PDF_PAGES = 100
BATCH_SIZE = 50


def _parse_language(code: str, label: str) -> LanguageCode:
    try:
        return LanguageCode(code)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported {label} language code.",
        ) from e


class DocumentTranslationResponse(BaseModel):
    plaintext: str
    markdown: str
    latex: str
    page_count: int
    block_count: int


@dataclass
class DocumentJob:
    layout: DocumentLayout
    source: SourceLanguage
    prompt: str


async def _read_document(
    file: UploadFile = File(...),
    target_language_code: str = Form(...),
    source_language_code: str | None = Form(None),
    state: StateDep = None,
    default_language: DefaultLanguageDep = None,
) -> DocumentJob:
    """Check an uploaded PDF and take out its text. Nothing goes to the model yet."""
    if file.content_type != "application/pdf" and not (
        file.filename and file.filename.lower().endswith(".pdf")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF files are supported for formatted document translation.",
        )

    target_code = _parse_language(target_language_code, "target")
    requested_source = (
        _parse_language(source_language_code, "source")
        if source_language_code
        else None
    )

    # Read one byte past the limit so an oversized file never sits in memory
    pdf_bytes = await file.read(MAX_PDF_SIZE + 1)
    if len(pdf_bytes) > MAX_PDF_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File too large. Maximum size is {MAX_PDF_SIZE // (1024 * 1024)} MB.",
        )

    try:
        layout = await asyncio.to_thread(extract_layout, pdf_bytes, MAX_PDF_PAGES)
    except (RuntimeError, ValueError) as e:
        # PyMuPDF: RuntimeError for corrupt or empty files, ValueError for protected ones
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not read the PDF. It may be corrupt or password-protected.",
        ) from e

    if layout.page_count > MAX_PDF_PAGES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many pages ({layout.page_count}). Maximum is {MAX_PDF_PAGES}.",
        )

    if not layout.blocks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No extractable text found in the PDF.",
        )

    source = _source_language(
        requested_source, [b.text for b in layout.blocks[:5]], state, default_language
    )
    return DocumentJob(layout, source, _translation_prompt(source.code, target_code))


async def _translate_pages(
    client: AsyncOpenAI, job: DocumentJob
) -> AsyncGenerator[tuple[int, list[LayoutBlock]]]:
    """Translate the blocks in place, and give each page once it is done."""
    for page_number, page in groupby(job.layout.blocks, key=lambda b: b.page_number):
        blocks = list(page)
        for start in range(0, len(blocks), BATCH_SIZE):
            batch = blocks[start : start + BATCH_SIZE]
            responses = await asyncio.gather(
                *(
                    client.responses.create(
                        model=config.LLM_MODEL,
                        input=job.prompt + block.text,
                        top_p=0.9,
                        temperature=0.1,
                    )
                    for block in batch
                )
            )
            for block, response in zip(batch, responses):
                block.replace_text(answer_text(response))
        yield page_number, blocks


def _render(layout: DocumentLayout) -> DocumentTranslationResponse:
    return DocumentTranslationResponse(
        plaintext=render_plaintext(layout.blocks),
        markdown=render_markdown(layout.blocks),
        latex=render_latex(layout.blocks),
        page_count=layout.page_count,
        block_count=len(layout.blocks),
    )


@router.post(
    "/document",
    summary="Translate PDF Document with Formatting",
    description="Extracts structured layout from a PDF, translates all blocks, and returns the result in three formats.",
    response_model=DocumentTranslationResponse,
    responses={
        400: {"description": "Invalid file type, file too large, or too many pages."},
        502: {"description": "The translation model reported an error."},
        503: {"description": "The translation model can't be reached."},
    },
)
async def translate_document(
    file: UploadFile = File(...),
    target_language_code: str = Form(...),
    source_language_code: str | None = Form(None),
    state: StateDep = None,
    default_language: DefaultLanguageDep = None,
) -> DocumentTranslationResponse:
    job = await _read_document(
        file, target_language_code, source_language_code, state, default_language
    )
    async for _ in _translate_pages(state.translation_model, job):
        pass
    return _render(job.layout)


async def _document_events(
    client: AsyncOpenAI, job: DocumentJob
) -> AsyncGenerator[dict[str, Any]]:
    yield {
        "pages": job.layout.page_count,
        "source": {"code": job.source.code, "detected": job.source.detected},
    }
    async with aclosing(_translate_pages(client, job)) as pages:
        async for page_number, blocks in pages:
            yield {"page": page_number, "text": render_plaintext(blocks)}
    yield {"done": True, **_render(job.layout).model_dump()}


@router.post(
    "/document/stream",
    summary="Translate PDF Document as a Stream",
    description="Takes the same form as `/translate/document` and sends each page as a server-sent event once it is translated. "
    'The first event is `{"pages": 3, "source": {...}}`, then comes `{"page": 1, "text": "..."}` for each page with text. '
    'The last has `"done": true` and the fields of the `/translate/document` response, or is `{"error": "..."}`. '
    "Close the connection to cancel.",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}},
        400: {"description": "Invalid file type, file too large, or too many pages."},
    },
)
async def translate_document_stream(
    state: StateDep, job: DocumentJob = Depends(_read_document)
) -> StreamingResponse:
    return _event_stream(_document_events(state.translation_model, job))
