# ── Build stage ────────────────────────────────────────────
FROM python:3.14-slim AS builder

# Build tools for compiling fasttext's C++ extensions
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ make \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Fail here rather than fetch a Python the runtime stage won't have
ENV UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock* .

# Pre-install pybind11<3 (fasttext 0.9.3 is incompatible with pybind11>=3)
RUN uv venv && uv pip install 'pybind11<3'
RUN uv sync --frozen --no-dev 2>/dev/null || uv sync --no-dev

COPY . .

# ── Runtime stage ─────────────────────────────────────────
FROM python:3.14-slim

# OCR engine, with the languages mapped in src/utils/ocr.py (English is built in)
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-spa tesseract-ocr-fra tesseract-ocr-deu \
    tesseract-ocr-ita tesseract-ocr-por tesseract-ocr-nld tesseract-ocr-rus \
    tesseract-ocr-chi-sim tesseract-ocr-jpn tesseract-ocr-kor tesseract-ocr-ara \
    tesseract-ocr-hin tesseract-ocr-tur tesseract-ocr-pol tesseract-ocr-ukr \
    tesseract-ocr-vie tesseract-ocr-tha tesseract-ocr-swe tesseract-ocr-dan \
    tesseract-ocr-fin tesseract-ocr-nor tesseract-ocr-ces tesseract-ocr-ron \
    tesseract-ocr-hun tesseract-ocr-ell tesseract-ocr-heb tesseract-ocr-ind \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /app /app

EXPOSE 8000

CMD ["/app/.venv/bin/fastapi", "run", "src/main.py", "--host", "0.0.0.0", "--port", "8000"]
