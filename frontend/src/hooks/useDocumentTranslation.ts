import { useState, useCallback, useRef, useMemo } from "react";
import { extractDocument, type ExtractionResult } from "../utils/documentExtractor";
import { streamTranslation, translateDocumentFormatted } from "../services/api";
import type { OutputFormat, FormattedDocumentOutput } from "../types";
import type { SourceLanguage } from "../utils/language";
import { splitText } from "../utils/splitText";

export interface Progress {
  completed: number;
  total: number;
  unit: "parts" | "pages";
}

export interface DocumentTranslationState {
  file: File | null;
  extraction: ExtractionResult | null;
  /** Grows while the translation is on its way. */
  translatedText: string;
  /** The translation was stopped or failed, so `translatedText` lacks the end. */
  isPartial: boolean;
  /** The server's finding, if the source language is left to it. */
  detectedSource: SourceLanguage | null;
  isExtracting: boolean;
  isTranslating: boolean;
  error: string | null;
  progress: Progress | null;
  handleFileSelect: (file: File) => void;
  removeFile: () => void;
  /** Translates `text` if given (e.g. a redacted copy), else the extracted text. */
  translate: (text?: string) => void;
  /** Cancels the translation, and keeps what has arrived of it. */
  stop: () => void;
  clearTranslation: () => void;
  // Formatted output (PDF only)
  isPdf: boolean;
  formattedOutput: FormattedDocumentOutput | null;
  activeFormat: OutputFormat;
  setActiveFormat: (format: OutputFormat) => void;
  translateFormatted: () => void;
}

export function useDocumentTranslation(
  targetLanguage: string,
  sourceLanguage: string | undefined,
): DocumentTranslationState {
  const [file, setFile] = useState<File | null>(null);
  const [extraction, setExtraction] = useState<ExtractionResult | null>(null);
  const [translatedText, setTranslatedText] = useState("");
  const [isExtracting, setIsExtracting] = useState(false);
  const [isTranslating, setIsTranslating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [isPartial, setIsPartial] = useState(false);
  const [detectedSource, setDetectedSource] = useState<SourceLanguage | null>(null);
  const [formattedOutput, setFormattedOutput] = useState<FormattedDocumentOutput | null>(null);
  const [activeFormat, setActiveFormat] = useState<OutputFormat>("plaintext");
  const abortRef = useRef<AbortController | undefined>(undefined);
  const extractionRun = useRef(0);

  const isPdf = useMemo(
    () => file?.type === "application/pdf" || (file?.name?.toLowerCase().endsWith(".pdf") ?? false),
    [file],
  );

  const clearTranslation = useCallback(() => {
    abortRef.current?.abort();
    setTranslatedText("");
    setFormattedOutput(null);
    setIsPartial(false);
    setDetectedSource(null);
    setError(null);
    setProgress(null);
    setIsTranslating(false);
  }, []);

  const handleFileSelect = useCallback((f: File) => {
    clearTranslation();
    setFile(f);
    // Text of the file before must not be scanned or sent for this one
    setExtraction(null);
    setActiveFormat("plaintext");
    setIsExtracting(true);

    // Ignore this extraction if another file is picked, or this one removed
    const run = ++extractionRun.current;

    extractDocument(f)
      .then((result) => {
        if (run !== extractionRun.current) return;
        setExtraction(result);
        if (!result.supported) {
          setError(`${result.formatName} format is not yet supported. Coming soon!`);
        } else if (!result.text.trim()) {
          setError("No extractable text found in this document.");
        }
      })
      .catch((err) => {
        if (run !== extractionRun.current) return;
        setError(err instanceof Error ? err.message : "Failed to extract text");
        setExtraction(null);
      })
      .finally(() => {
        if (run === extractionRun.current) setIsExtracting(false);
      });
  }, [clearTranslation]);

  const removeFile = useCallback(() => {
    clearTranslation();
    extractionRun.current++;
    setFile(null);
    setExtraction(null);
    setActiveFormat("plaintext");
    setIsExtracting(false);
  }, [clearTranslation]);

  /** Runs a translation that reports through setters which end with it. */
  const run = useCallback(
    (
      unit: Progress["unit"],
      start: (
        onSource: (source: SourceLanguage) => void,
        onProgress: (translation: string, completed: number, total: number) => void,
        signal: AbortSignal,
      ) => Promise<void>,
    ) => {
      clearTranslation();
      const controller = new AbortController();
      abortRef.current = controller;
      const { signal } = controller;
      setIsTranslating(true);

      start(
        (source) => {
          if (!signal.aborted) setDetectedSource(source);
        },
        (translation, completed, total) => {
          if (signal.aborted) return;
          setTranslatedText(translation);
          setProgress({ completed, total, unit });
        },
        signal,
      )
        .catch((err) => {
          if (signal.aborted) return;
          setIsPartial(true);
          setError(err instanceof Error ? err.message : "Translation failed");
        })
        .finally(() => {
          if (!signal.aborted) setIsTranslating(false);
        });
    },
    [clearTranslation],
  );

  const translate = useCallback((text = extraction?.text) => {
    if (!text?.trim()) return;

    const pieces = splitText(text);
    run("parts", (onSource, onProgress, signal) => {
      onProgress("", 0, pieces.length);
      return streamTranslation(
        pieces,
        targetLanguage,
        sourceLanguage,
        {
          onSource,
          onProgress: (translation, completed) =>
            onProgress(translation, completed, pieces.length),
        },
        signal,
      );
    });
  }, [extraction, targetLanguage, sourceLanguage, run]);

  const translateFormatted = useCallback(() => {
    if (!file || !isPdf) return;

    run("pages", async (onSource, onProgress, signal) => {
      const output = await translateDocumentFormatted(
        file,
        targetLanguage,
        sourceLanguage,
        { onSource, onProgress },
        signal,
      );
      if (signal.aborted) return;
      setFormattedOutput(output);
      setTranslatedText(output.plaintext);
    });
  }, [file, isPdf, targetLanguage, sourceLanguage, run]);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    setIsPartial(true);
    setIsTranslating(false);
  }, []);

  return {
    file,
    extraction,
    translatedText,
    isPartial,
    detectedSource,
    isExtracting,
    isTranslating,
    error,
    progress,
    handleFileSelect,
    removeFile,
    translate,
    stop,
    clearTranslation,
    isPdf,
    formattedOutput,
    activeFormat,
    setActiveFormat,
    translateFormatted,
  };
}
