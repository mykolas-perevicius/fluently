<div align="center">

# Fluently

**Translate everything. Privately.**

A fast, privacy-first translation platform for text, images, and documents — powered by local AI inference.

Your text stays on the computers you run it on. No per-character billing. No accounts required.

[![Python 3.14+](https://img.shields.io/badge/python-3.14+-3776AB?logo=python&logoColor=white)](#tech-stack)
[![React 19](https://img.shields.io/badge/react-19-61DAFB?logo=react&logoColor=black)](#tech-stack)
[![FastAPI](https://img.shields.io/badge/fastapi-0.115+-009688?logo=fastapi&logoColor=white)](#tech-stack)
[![License](https://img.shields.io/badge/license-TBD-lightgrey)](#license)

---

[Features](#features) · [Quick Start](#quick-start-macos) · [Architecture](#architecture) · [API](#api-endpoints) · [Docs](#documentation) · [Contributing](#contributing)

</div>

---

## Features

| Capability | Status | Description |
|:-----------|:------:|:------------|
| **Text translation** | ✅ | Batch translate up to 50 strings per request with auto language detection |
| **Image translation** | ✅ | Extract + translate text from images via OCR and handwriting vision AI |
| **Document translation** | ✅ | PDF layout extraction with formatted output in Plain, Markdown, and LaTeX |
| **PII detection & redaction** | ✅ | For text and documents: hybrid regex + AI detection with mask, asterisk, or synthetic redaction |
| **Language detection** | ✅ | FastText-based auto-detection across 176 languages |
| **Streaming** | ✅ | Text and document translations appear as they are made, and can be stopped |

---

## Quick Start (macOS)

### Prerequisites

Install system dependencies with [Homebrew](https://brew.sh):

```bash
brew install uv node ollama tesseract tesseract-lang
```

| Tool | Purpose |
|:-----|:--------|
| **[uv](https://github.com/astral-sh/uv)** | Python package manager (installs Python 3.14 automatically) |
| **[Node.js](https://nodejs.org/) 22+** | Frontend toolchain |
| **[Ollama](https://ollama.com/)** | Local LLM inference |
| **[Tesseract](https://github.com/tesseract-ocr/tesseract)** | OCR engine for printed text; `tesseract-lang` adds every language but English |

### One-command setup

```bash
git clone https://github.com/<org>/fluently.git
cd fluently
make setup        # installs Python + Node deps, copies .env
```

### Download the models

```bash
ollama pull translategemma:12b
curl -Lo backend/models/fasttext/lid.176.bin \
  https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin
```

> The translation model is ~7 GB and the language detection model ~130 MB. You only need to do this once. The backend does not start without the second one.

### Start everything

```bash
make dev
```

This runs **Ollama + Backend + Frontend** in one terminal with clean `Ctrl+C` shutdown.

| Service | URL |
|:--------|:----|
| Frontend | [`http://localhost:5173`](http://localhost:5173) |
| Backend API | [`http://localhost:8000`](http://localhost:8000) |
| API Docs (Swagger) | [`http://localhost:8000/docs`](http://localhost:8000/docs) |

### Alternative: Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

This needs `lid.176.bin` from the step above and an NVIDIA GPU. Without one, remove the `deploy:` block under `ollama` in `docker-compose.yml`.

### Alternative: Manual (separate terminals)

```bash
# Terminal 1 — Ollama
ollama serve

# Terminal 2 — Backend
cd backend && uv run fastapi dev src/main.py

# Terminal 3 — Frontend
cd frontend && npm run dev
```

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                        Frontend                          │
│              React 19 + Vite + TailwindCSS               │
│                                                          │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐               │
│  │   Text   │  │  Image   │  │   PDF    │  ← input modes │
│  │  Editor  │  │  Upload  │  │  Upload  │               │
│  └────┬─────┘  └────┬─────┘  └────┬─────┘               │
│       └──────────────┼──────────────┘                    │
│                      │ HTTP                              │
└──────────────────────┼───────────────────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────────────────┐
│                    FastAPI Backend                         │
│                                                           │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐      │
│  │ /translate/   │ │ /translate/  │ │  /pii/       │      │
│  │  text         │ │  image,      │ │  detect,     │      │
│  │               │ │  document    │ │  redact      │      │
│  └──────┬────────┘ └──────┬──────┘ └──────┬───────┘      │
│         │                 │               │               │
│         ▼                 ▼               ▼               │
│  ┌────────────────────────────────────────────────┐      │
│  │              Domain Logic (utils/)              │      │
│  │                                                 │      │
│  │  Translation · Language Detection · PII · PDF   │      │
│  └───────────────────┬─────────────────────────────┘      │
│                      │                                    │
│          ┌───────────┼───────────┐                        │
│          ▼           ▼           ▼                        │
│  ┌────────────┐ ┌──────────┐ ┌──────────┐                │
│  │  FastText   │ │  LLM     │ │ Tesseract │               │
│  │  (lang ID)  │ │  Client  │ │  (OCR)    │               │
│  └────────────┘ └────┬─────┘ └──────────┘                │
│                      │                                    │
└──────────────────────┼────────────────────────────────────┘
                       │
                ┌──────┴──────┐
                ▼             ▼
         ┌──────────┐  ┌──────────┐
         │  Ollama   │  │   vLLM   │
         │  (dev)    │  │  (prod)  │
         └──────────┘  └──────────┘
              TranslateGemma 12B
```

<div align="center">

*Full architecture deep-dive: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)*

</div>

---

## API Endpoints

| Method | Endpoint | Description |
|:-------|:---------|:------------|
| `POST` | `/translate/` | Translate an array of text strings |
| `POST` | `/translate/stream` | Translate text, sent as server-sent events while the model writes |
| `POST` | `/translate/image` | Extract and translate text from an image |
| `POST` | `/translate/document` | Translate a PDF with layout-aware formatting (Plain, Markdown, LaTeX) |
| `POST` | `/translate/document/stream` | The same, sent page by page as server-sent events |
| `GET`  | `/pii/status` | Whether the scan may run, and if the model is on this computer |
| `POST` | `/pii/detect` | Detect PII using hybrid regex + LLM |
| `POST` | `/pii/redact` | Redact PII with mask, asterisk, or synthetic strategy |
| `GET`  | `/health` | Liveness check |

<div align="center">

*Full API reference with request/response examples: [`docs/API.md`](docs/API.md)*

</div>

---

## Project Structure

```
fluently/
├── backend/                ← FastAPI translation API (Python 3.14)
│   ├── src/
│   │   ├── routers/            translate.py · pii.py · health.py
│   │   ├── utils/              language detection · OCR · PDF layout
│   │   │                       format renderers · PII detector/redactor
│   │   ├── main.py             app factory + lifespan
│   │   ├── config.py           env-based configuration
│   │   └── dependencies.py     FastAPI dependency injection
│   └── tests/              ← unit tests
│
├── frontend/               ← React 19 + Vite + TailwindCSS (TypeScript)
│   └── src/
│       ├── components/         TranslatePage · DocumentTranslatePanel
│       │                       ImageTranslatePanel · LandingPage
│       ├── hooks/              useTranslation · useImageTranslation
│       │                       useDocumentTranslation · usePIIDetection
│       ├── services/           api.ts (typed API client)
│       └── types/              shared TypeScript interfaces
│
├── docs/                   ← Architecture, API reference, roadmap
├── e2e/                    ← Browser tests against the containers (run in CI)
├── scripts/                ← Dev runner, test materials, Playwright walkthrough
├── Makefile                ← make setup · make dev · make test · make lint
├── docker-compose.yml
├── .env.example
└── CONTRIBUTING.md
```

---

## Privacy

- **Where your text goes.** From the browser to the backend, and from there to the model at `LLM_BASE_URL`. By default both run on your own computer. If you point `LLM_BASE_URL` at another machine, your text goes to that machine. Nothing is encrypted on the way unless you put HTTPS in front.
- **What is kept.** No accounts, database or history. Large uploads and images pass through temporary files, which are deleted after the request.
- **What is logged.** Request paths and the types of errors, not the text you submit or its translation. `OPENAI_LOG=debug` changes that: it makes the model client log every prompt.
- **What is downloaded.** Packages and models, during setup. After that the app works offline and loads its fonts from its own server. One exception: the API docs page at `/docs` loads Swagger UI from a CDN.
- **What the scan for personal data covers.** Text and plain-text document translation, when you switch it on. The model then translates only the text you approved. "Translate with Formatting" and image translation always send the original.
- **What the scan reads.** The original text. Fixed patterns look for things like e-mail addresses and phone numbers, and the AI model at `LLM_BASE_URL` looks for names and addresses. So the scan runs only if that model is on this computer: `localhost`, `host.docker.internal`, or the `ollama` service in Docker Compose. Any other address is refused unless you set `ALLOW_REMOTE_SCAN=true`, and then your original text goes there.

### What the scan can miss

Look at the text yourself if it matters. The scan is a help, not a guarantee.

- A name that the model doesn't notice, or that the text tells it to ignore. Once it has named someone, every spelling of that name is looked up: capitals, accents, line breaks, look-alike letters.
- Nicknames, initials, and descriptions such as "my neighbour the dentist".
- Names of one or two letters inside a longer word, and three-letter names there in other capitals ("annsmith" when only "Ann" was found).
- Text in pictures, and names that a PDF stores in an odd order, for example across two columns.
- Asterisks are as many as the characters they replace, so they tell how long a name is.

---

## Data Flow

### Text Translation

```
User types → debounce 500ms (or, with the scan on: scan → review → redact) → POST /translate/stream → show each piece as it arrives
  → If streaming fails: POST /translate/ → display result
```

### Image Translation

```
User drops image → base64 encode → POST /translate/image
  → Classifier picks pipeline: Tesseract OCR (printed) or Vision model (handwritten)
  → Translate extracted text → display
```

### Document Translation

```
Plain: text is taken out in the browser → split into pieces of up to 4,000 characters
  → POST /translate/stream → shown as it arrives
```

### Document Translation with Formatting (PDF)

```
User uploads PDF → POST /translate/document/stream (multipart)
  → PyMuPDF extracts structured blocks (headings, paragraphs, lists, tables)
  → Font-size histogram classifies headings vs body text
  → Translated page by page, up to 50 blocks at a time → each page is shown when it is done
  → Three renderers produce plaintext / markdown / LaTeX
  → Frontend shows format tabs with download buttons
```

### PII Detection & Redaction

```
User enables PII toggle → POST /pii/detect
  → Refused if the model is on another computer (see Privacy)
  → Regex pass: emails, phones, SSNs, credit cards, IBANs, IPs
  → LLM pass: names, addresses, organizations (in parallel)
  → User reviews & confirms entities → POST /pii/redact
  → Redacted text fed into translation pipeline
```

---

## Tech Stack

<div align="center">

| Layer | Technology |
|:------|:-----------|
| **Backend** | FastAPI · Python 3.14 · FastText · PyMuPDF · Tesseract · Ollama / vLLM |
| **Frontend** | React 19 · TypeScript · Vite · TailwindCSS |
| **AI Model** | TranslateGemma 12B (100+ language pairs) |
| **Infra** | Docker Compose · GitHub Actions |

</div>

---

## Make Commands

```bash
make setup      # Install all dependencies, copy .env.example to .env
make dev        # Start Ollama + backend + frontend (one terminal)
make test       # Run backend pytest + frontend type-check and vitest
make lint       # Ruff + Black (backend) + ESLint (frontend)
make format     # Auto-format all code
make check      # lint + test combined
make up         # Docker Compose up --build
make down       # Docker Compose down
make clean      # Remove caches and build artifacts
```

---

## Documentation

| Document | Description |
|:---------|:------------|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System design, component architecture, data flows, key decisions |
| [`docs/API.md`](docs/API.md) | Full API reference with request/response examples |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | Feature roadmap across 5 phases |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Branch strategy, dev workflow, code style |
| [`backend/`](backend/) | Backend-specific setup and development |
| [`frontend/`](frontend/) | Frontend-specific setup and development |

---

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for branch strategy, workflow, and code style guidelines.

```bash
# Quick contribution flow
git checkout -b feat/your-feature dev
# ... make changes ...
make check                    # lint + test before pushing
git push -u origin feat/your-feature
# Open PR → dev
```

---

## License

TBD — See individual component licenses in `backend/` and `frontend/`.

The Inter, Inter Tight and Lora fonts are bundled from [Fontsource](https://fontsource.org) under the [SIL Open Font License 1.1](https://openfontlicense.org).

The FastText language identification model (`lid.176.bin`) is distributed under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
