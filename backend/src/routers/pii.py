"""PII detection and redaction endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

import config
from dependencies import StateDep
from utils.llm import is_on_this_computer
from utils.pii_detector import PIIEntity as PIIEntityInternal
from utils.pii_detector import detect_pii
from utils.pii_redactor import RedactionStrategy, redact_text

router = APIRouter(prefix="/pii", tags=["pii"])


# ── Request / Response models ──────────────────────────────────────


class PIIEntityModel(BaseModel):
    type: str
    value: str
    start: int
    end: int
    confidence: float
    source: str
    uncertain: bool = Field(
        False,
        description="True if this may be something else, like a longer word that contains a name.",
    )


MAX_TEXT_LENGTH = 200_000


class PIIStatusResponse(BaseModel):
    model_is_local: bool = Field(
        ..., description="Whether the model runs on the same computer as this API."
    )
    scan_allowed: bool = Field(
        ...,
        description="False if the model is on another computer and ALLOW_REMOTE_SCAN isn't set.",
    )


class PIIDetectRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT_LENGTH)


class PIIDetectResponse(BaseModel):
    entities: list[PIIEntityModel]
    degraded: bool = Field(
        ...,
        description="True if the AI pass was incomplete, so names, addresses and other contextual PII may be missing.",
    )


class PIIRedactRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT_LENGTH)
    entities: list[PIIEntityModel]
    strategy: RedactionStrategy = RedactionStrategy.MASK


class PIIRedactResponse(BaseModel):
    redacted_text: str
    redaction_count: int


# ── Endpoints ──────────────────────────────────────────────────────


@router.get("/status", response_model=PIIStatusResponse)
async def scan_status() -> PIIStatusResponse:
    """Where the scan would send the original text, and whether it may."""
    local = is_on_this_computer(config.LLM_BASE_URL)
    return PIIStatusResponse(
        model_is_local=local, scan_allowed=local or config.ALLOW_REMOTE_SCAN
    )


@router.post(
    "/detect",
    response_model=PIIDetectResponse,
    responses={
        403: {"description": "The model is on another computer. Nothing was sent."}
    },
)
async def detect(body: PIIDetectRequest, state: StateDep) -> PIIDetectResponse:
    """Detect PII in the given text using regex + LLM hybrid approach.

    The model gets the original text, so by default it has to be on this computer.
    """
    if not (await scan_status()).scan_allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The model is on another computer, and the scan would send it "
            "the original text. To allow that, set ALLOW_REMOTE_SCAN=true.",
        )
    scan = await detect_pii(body.text, state.translation_model)
    return PIIDetectResponse(
        entities=[
            PIIEntityModel(
                type=e.type,
                value=e.value,
                start=e.start,
                end=e.end,
                confidence=e.confidence,
                source=e.source,
                uncertain=e.uncertain,
            )
            for e in scan.entities
        ],
        degraded=scan.degraded,
    )


@router.post("/redact", response_model=PIIRedactResponse)
async def redact(body: PIIRedactRequest) -> PIIRedactResponse:
    """Redact specified PII entities from text."""
    if any(
        e.start < 0 or not e.value or body.text[e.start : e.end] != e.value
        for e in body.entities
    ):
        # Something else would be replaced, and the value would stay readable
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The findings don't belong to this text. Scan it again.",
        )
    internal_entities = [
        PIIEntityInternal(
            type=e.type,
            value=e.value,
            start=e.start,
            end=e.end,
            confidence=e.confidence,
            source=e.source,
        )
        for e in body.entities
    ]
    result = redact_text(body.text, internal_entities, body.strategy)
    return PIIRedactResponse(
        redacted_text=result,
        redaction_count=len(body.entities),
    )
