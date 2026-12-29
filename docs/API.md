# Fluently API Reference

> Auto-generated OpenAPI docs available at `http://localhost:8000/docs` when the backend is running.
> This document provides a human-readable summary.

---

## Base URL

| Environment | URL |
|-------------|-----|
| Development | `http://localhost:8000` |
| Frontend proxy | `/api` (Vite proxies to backend) |
| Production | TBD |

---

## Endpoints

### `GET /health`

Liveness check.

**Response:** `200 OK`
```json
{ "status": "ok" }
```

---

### `POST /translate/`

Translate an array of text strings.

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `contents` | `string[]` | Yes | 1–50 text strings to translate |
| `targetLanguageCode` | `string` | Yes | ISO 639-1 target language code |
| `sourceLanguageCode` | `string` | No | ISO 639-1 source code. Auto-detected if omitted. |

**Example:**
```json
{
  "contents": ["Hello, how are you?"],
  "targetLanguageCode": "es"
}
```

**Response:** `200 OK` — array of translated strings
```json
["Hola, ¿cómo estás?"]
```

**Errors:**
- `422` — Validation error, including an unsupported language code
- `502` — The translation model reported an error, or isn't installed
- `503` — The translation model can't be reached

A `422` lists what was wrong and where. It does not repeat the submitted text.

---

### `POST /translate/stream`

Translate text and receive it while the model writes it. Takes the same body as `POST /translate/`; the texts are translated one after another.

**Response:** `200 OK`, `text/event-stream`. Each event is one line of JSON:

```
data: {"source": {"code": "en", "detected": true}}

data: {"index": 0, "delta": "Hola"}

data: {"index": 0, "delta": ", ¿cómo estás?"}

data: {"done": true}
```

`source` comes first, and only if you gave no `sourceLanguageCode`. `detected` is `false` if the text didn't tell; `code` is then taken from `Accept-Language`, or English.

`index` says which of `contents` the piece belongs to. The translation is complete only when `done` arrives. If the model fails, before or during the translation, the last event is `{"error": "…"}` instead. It has `"incomplete": true` if the model stopped before the end, for example at its length limit.

Close the connection to cancel. That stops the model too.

**Errors:**
- `422` — Validation error, including an unsupported language code

---

### `POST /translate/image`

Extract and translate text from an image.

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `image` | `string` (base64) | Yes | Base64-encoded image data. Max 5MB. PNG or JPEG. |
| `targetLanguageCode` | `string` | Yes | ISO 639-1 target language code |
| `sourceLanguageCode` | `string` | No | ISO 639-1 source code. Auto-detected if omitted. |

**Example:**
```json
{
  "image": "data:image/png;base64,iVBORw0KGgo...",
  "targetLanguageCode": "es"
}
```

**Response:** `200 OK` — translated text as a string. `X-Text-Type` says how it was read. `X-Detected-Language` has the language code, if it was detected.
```json
"Texto traducido de la imagen"
```

**Errors:**
- `422` — Invalid image format or encoding, or an unsupported language code
- `502` — The translation model reported an error, or isn't installed
- `503` — The translation model can't be reached

---

## Supported Languages

The API supports 600+ ISO 639-1 language codes and regional variants. The full enum is defined in `backend/src/utils/language.py`.

**Common codes:** `en`, `es`, `fr`, `de`, `it`, `pt`, `nl`, `ru`, `zh`, `ja`, `ko`, `ar`, `hi`, `tr`, `pl`, `uk`, `vi`, `th`, `sv`

---

## Headers

| Header | Required | Description |
|--------|----------|-------------|
| `Content-Type` | Yes | `application/json` for most endpoints; `multipart/form-data` for `/translate/document` |
| `Accept-Language` | No | RFC 7231 header; used as fallback for source language detection |

---

### `POST /translate/document`

Translate a PDF document with layout-aware formatting. Extracts structured blocks (headings, paragraphs, lists, tables) via PyMuPDF, translates all blocks, and returns the result in three formats.

**Content-Type:** `multipart/form-data`

**Form Fields:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `file` | `file` | Yes | PDF file to translate. Max 10MB, max 100 pages. |
| `target_language_code` | `string` | Yes | ISO 639-1 target language code |
| `source_language_code` | `string` | No | ISO 639-1 source code. Auto-detected if omitted. |

**Example:**
```bash
curl -X POST http://localhost:8000/translate/document \
  -F file=@document.pdf \
  -F target_language_code=es
```

**Response:** `200 OK`
```json
{
  "plaintext": "INTRODUCTION\n============\n...",
  "markdown": "# Introduction\n\n...",
  "latex": "\\documentclass{article}\n...",
  "page_count": 5,
  "block_count": 42
}
```

**Errors:**
- `400` — Not a PDF, file too large, too many pages, no text found, or unsupported language
- `502` — The translation model reported an error, or isn't installed
- `503` — The translation model can't be reached

---

### `POST /translate/document/stream`

Takes the same form as `POST /translate/document` and sends each page once it is translated.

**Response:** `200 OK`, `text/event-stream`:

```
data: {"pages": 2, "source": {"code": "en", "detected": true}}

data: {"page": 1, "text": "…"}

data: {"page": 2, "text": "…"}

data: {"done": true, "plaintext": "…", "markdown": "…", "latex": "…", "page_count": 2, "block_count": 9}
```

Pages without text are left out. Errors during the translation are an event, as in `/translate/stream`. A file that can't be read is a `400`.

---

### `GET /pii/status`

Whether the scan may run. It gives the model the original text, so by default the model has to be on the same computer as the API.

**Response:** `200 OK`
```json
{ "model_is_local": true, "scan_allowed": true }
```

---

### `POST /pii/detect`

Detect personally identifiable information in text using a hybrid approach: regex patterns for structured PII (emails, phones, SSNs, credit cards, IP addresses) and LLM for contextual PII (names, addresses, organizations).

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `text` | `string` | Yes | Text to scan for PII. Max 200,000 characters. |

**Example:**
```json
{
  "text": "Contact John Smith at john@example.com or 555-123-4567."
}
```

**Response:** `200 OK`
```json
{
  "entities": [
    { "type": "PERSON_NAME", "value": "John Smith", "start": 8, "end": 18, "confidence": 0.85, "source": "llm", "uncertain": false },
    { "type": "EMAIL", "value": "john@example.com", "start": 22, "end": 38, "confidence": 0.95, "source": "regex", "uncertain": false },
    { "type": "PHONE", "value": "555-123-4567", "start": 42, "end": 54, "confidence": 0.95, "source": "regex", "uncertain": false }
  ],
  "degraded": false
}
```

`uncertain` is `true` for a finding that may be something else: a longer word that holds a name ("Annual" for "Ann"), or part of a full name on its own.

**Errors:**
- `403` — The model is on another computer and `ALLOW_REMOTE_SCAN` isn't set. Nothing was sent.

`degraded` is `true` when the LLM pass was incomplete (the model failed or timed out, or part of its reply was unusable). The regex findings are still there, but names, addresses and organizations may be missing. Show this to the user before they rely on the scan.

---

### `POST /pii/redact`

Redact specified PII entities from text using a chosen strategy.

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `text` | `string` | Yes | Original text containing PII |
| `entities` | `PIIEntity[]` | Yes | Entities to redact (from `/pii/detect` response) |
| `strategy` | `string` | No | `"mask"` (default), `"asterisk"`, or `"synthetic"` |

**Response:** `200 OK`
```json
{
  "redacted_text": "Contact [PERSON_NAME] at [EMAIL] or [PHONE].",
  "redaction_count": 3
}
```

**Errors:**
- `422` — A finding doesn't match the text at its position, so redacting it would leave it readable

---

## Future Endpoints (planned)

| Endpoint | Description |
|----------|-------------|
| `GET /languages` | List supported languages |
