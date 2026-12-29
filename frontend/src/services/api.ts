/**
 * Fluently API client.
 *
 * In development, Vite proxies /api → http://localhost:8000.
 * In production, set VITE_API_URL to the backend URL.
 */

import type { FormattedDocumentOutput, PIIEntity, RedactionStrategy } from "../types";
import type { SourceLanguage } from "../utils/language";
import type { Piece } from "../utils/splitText";

const BASE_URL = import.meta.env.VITE_API_URL ?? "/api";

class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** FastAPI puts the reason in `detail`: a string, or a list for validation errors. */
async function toApiError(res: Response): Promise<ApiError> {
  let message = `Request failed (${res.status})`;
  try {
    const { detail } = await res.json();
    if (typeof detail === "string") {
      message = detail;
    } else if (Array.isArray(detail)) {
      message = detail.map((d: { msg: string }) => d.msg).join("; ");
    }
  } catch {
    // Not JSON, e.g. an HTML error page from the proxy
  }
  return new ApiError(res.status, message);
}

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
    ...options,
  });

  if (!res.ok) {
    throw await toApiError(res);
  }

  return res.json() as Promise<T>;
}

/**
 * Translate an array of text strings.
 */
export async function translateText(
  contents: string[],
  targetLanguageCode: string,
  sourceLanguageCode?: string,
  signal?: AbortSignal,
): Promise<string[]> {
  return request<string[]>("/translate/", {
    method: "POST",
    signal,
    body: JSON.stringify({
      contents,
      targetLanguageCode,
      ...(sourceLanguageCode && { sourceLanguageCode }),
    }),
  });
}

/** The model stopped before the end. What has arrived is right, but not all. */
export class IncompleteTranslationError extends Error {}

interface StreamEvent {
  error?: string;
  incomplete?: boolean;
  done?: boolean;
  source?: SourceLanguage;
}

/**
 * Passes on the server-sent events of a reply, up to and including the one that
 * says it is done. Throws if the translation stops before that.
 */
async function readEvents<T extends StreamEvent>(
  res: Response,
  onEvent: (event: T) => void,
): Promise<void> {
  if (!res.ok || !res.body) {
    throw await toApiError(res);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read();
    if (done) throw new Error("The translation stopped partway.");

    // Network chunks can end anywhere, even inside a character
    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? "";

    for (const event of events) {
      const data = JSON.parse(event.replace(/^data: /, "")) as T;
      if (data.error) {
        throw data.incomplete
          ? new IncompleteTranslationError(data.error)
          : new Error(data.error);
      }
      onEvent(data);
      if (data.done) return;
    }
  }
}

/** The API takes this many texts per request. */
const MAX_TEXTS = 50;

interface TextHandlers {
  /** Only called if no source language was given. */
  onSource?: (source: SourceLanguage) => void;
  /** The translation so far, and how many of the pieces are finished. */
  onProgress: (translation: string, completed: number) => void;
}

/**
 * Translate pieces of a text one after another, passing on the translation as
 * the model writes it. Resolves once it is complete, and throws if it stops
 * before that.
 */
export async function streamTranslation(
  pieces: Piece[],
  targetLanguageCode: string,
  sourceLanguageCode: string | undefined,
  { onSource, onProgress }: TextHandlers,
  signal?: AbortSignal,
): Promise<void> {
  let translation = "";
  let current = 0;
  let source = sourceLanguageCode;

  const moveTo = (piece: number) => {
    for (; current < piece; current++) translation += pieces[current]!.after;
  };

  for (let start = 0; start < pieces.length; start += MAX_TEXTS) {
    const res = await fetch(`${BASE_URL}/translate/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal,
      body: JSON.stringify({
        contents: pieces.slice(start, start + MAX_TEXTS).map((p) => p.text),
        targetLanguageCode,
        ...(source && { sourceLanguageCode: source }),
      }),
    });

    await readEvents<StreamEvent & { index?: number; delta?: string }>(res, (event) => {
      if (event.source) {
        // The rest is in the same language, whatever it looks like by itself
        source = event.source.code;
        onSource?.(event.source);
      }
      if (event.index !== undefined) {
        moveTo(start + event.index);
        translation += event.delta ?? "";
        onProgress(translation, current);
      }
    });
    moveTo(Math.min(start + MAX_TEXTS, pieces.length));
    onProgress(translation, current);
  }
}

/** The same without streaming, for when something in between doesn't support it. */
export async function translatePieces(
  pieces: Piece[],
  targetLanguageCode: string,
  sourceLanguageCode?: string,
  signal?: AbortSignal,
): Promise<string> {
  let translation = "";
  for (let start = 0; start < pieces.length; start += MAX_TEXTS) {
    const batch = pieces.slice(start, start + MAX_TEXTS);
    const results = await translateText(
      batch.map((p) => p.text),
      targetLanguageCode,
      sourceLanguageCode,
      signal,
    );
    batch.forEach((piece, i) => {
      translation += (results[i] ?? "") + piece.after;
    });
  }
  return translation;
}

/**
 * Translate text extracted from an image.
 * Returns translation text and the X-Text-Type header (printed/handwritten/mixed).
 */
export async function translateImage(
  imageBase64: string,
  targetLanguageCode: string,
  sourceLanguageCode?: string,
): Promise<{ text: string; textType: string; source: SourceLanguage | null }> {
  const res = await fetch(`${BASE_URL}/translate/image`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      image: imageBase64,
      targetLanguageCode,
      ...(sourceLanguageCode && { sourceLanguageCode }),
    }),
  });

  if (!res.ok) {
    throw await toApiError(res);
  }

  const text = await res.json() as string;
  const textType = res.headers.get("X-Text-Type") ?? "printed";
  const detected = res.headers.get("X-Detected-Language");
  return { text, textType, source: detected ? { code: detected, detected: true } : null };
}

interface DocumentHandlers {
  onSource?: (source: SourceLanguage) => void;
  /** The pages so far, as plain text, and how many of them are finished. */
  onProgress: (translation: string, completed: number, total: number) => void;
}

interface DocumentEvent extends StreamEvent {
  pages?: number;
  page?: number;
  text?: string;
  plaintext: string;
  markdown: string;
  latex: string;
  page_count: number;
  block_count: number;
}

/**
 * Translate a PDF document with formatting preservation, page by page.
 * Uses the backend's PyMuPDF layout extraction + format renderers.
 */
export async function translateDocumentFormatted(
  file: File,
  targetLanguageCode: string,
  sourceLanguageCode: string | undefined,
  { onSource, onProgress }: DocumentHandlers,
  signal?: AbortSignal,
): Promise<FormattedDocumentOutput> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("target_language_code", targetLanguageCode);
  if (sourceLanguageCode) {
    formData.append("source_language_code", sourceLanguageCode);
  }

  const res = await fetch(`${BASE_URL}/translate/document/stream`, {
    method: "POST",
    body: formData,
    signal,
  });

  const pages: string[] = [];
  let total = 0;
  let output!: FormattedDocumentOutput;
  await readEvents<DocumentEvent>(res, (event) => {
    if (event.source && !sourceLanguageCode) onSource?.(event.source);
    if (event.pages !== undefined) {
      total = event.pages;
      onProgress("", 0, total);
    }
    if (event.page !== undefined) {
      pages.push(event.text ?? "");
      onProgress(pages.join("\n"), event.page, total);
    }
    if (event.done) {
      output = {
        plaintext: event.plaintext,
        markdown: event.markdown,
        latex: event.latex,
        pageCount: event.page_count,
        blockCount: event.block_count,
      };
    }
  });
  return output;
}

/**
 * Whether the scan would send the original text to another computer, and
 * whether the server allows that.
 */
export async function scanStatus(): Promise<{
  model_is_local: boolean;
  scan_allowed: boolean;
}> {
  return request("/pii/status");
}

/**
 * Detect PII entities in text.
 */
export async function detectPII(text: string): Promise<{
  entities: PIIEntity[];
  /** The AI pass was incomplete: names, addresses and the like may be missing. */
  degraded: boolean;
}> {
  return request("/pii/detect", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

/**
 * Redact PII entities from text using the chosen strategy.
 */
export async function redactPII(
  text: string,
  entities: PIIEntity[],
  strategy: RedactionStrategy = "mask",
): Promise<{ redacted_text: string; redaction_count: number }> {
  return request("/pii/redact", {
    method: "POST",
    body: JSON.stringify({ text, entities, strategy }),
  });
}

/**
 * Health check.
 */
export async function healthCheck(): Promise<{ status: string }> {
  return request<{ status: string }>("/health");
}

export { ApiError };
