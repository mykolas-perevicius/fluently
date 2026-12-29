import { useState, useEffect, useCallback, useRef } from "react";
import {
  IncompleteTranslationError,
  streamTranslation,
  translatePieces,
} from "../services/api";
import type { SourceLanguage } from "../utils/language";
import { splitText } from "../utils/splitText";

interface UseTranslationOptions {
  debounceMs?: number;
  /** Translate only what approve() is given, not the text as it is typed. */
  scanFirst?: boolean;
}

interface UseTranslationReturn {
  sourceText: string;
  setSourceText: (text: string) => void;
  translatedText: string;
  sourceLanguage: string | undefined;
  setSourceLanguage: (lang: string | undefined) => void;
  targetLanguage: string;
  setTargetLanguage: (lang: string) => void;
  /** The server's finding, if the source language is left to it. */
  detectedSource: SourceLanguage | null;
  /** True until the translation is complete; `translatedText` grows meanwhile. */
  isLoading: boolean;
  /** `translatedText` may hold the part that arrived before the error. */
  error: string | null;
  swap: () => void;
  /** Cancels the translation, and keeps what has arrived of it. */
  stop: () => void;
  /** Translates `safeText`, for as long as the text it was made from stands. */
  approve: (original: string, safeText: string) => void;
  withdrawApproval: () => void;
}

export function useTranslation(
  options: UseTranslationOptions = {},
): UseTranslationReturn {
  const { debounceMs = 500, scanFirst = false } = options;

  const [sourceText, setSourceText] = useState("");
  const [translatedText, setTranslatedText] = useState("");
  const [sourceLanguage, setSourceLanguage] = useState<string | undefined>(
    undefined,
  );
  const [targetLanguage, setTargetLanguage] = useState("es");
  const [detectedSource, setDetectedSource] = useState<SourceLanguage | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [approved, setApproved] = useState<{ original: string; safeText: string } | null>(
    null,
  );

  const controllerRef = useRef<AbortController>(undefined);

  // The only text that is ever sent. With the scan on, that is nothing until
  // this very text has been scanned and approved.
  let textToSend = sourceText;
  if (scanFirst) {
    textToSend = approved?.original === sourceText ? approved.safeText : "";
  }

  useEffect(() => {
    if (!textToSend.trim()) {
      setTranslatedText("");
      setDetectedSource(null);
      setError(null);
      setIsLoading(false);
      return;
    }

    const controller = new AbortController();
    controllerRef.current = controller;
    const { signal } = controller;

    const translate = async () => {
      if (signal.aborted) return;
      setIsLoading(true);
      setError(null);
      setTranslatedText("");
      setDetectedSource(null);
      const pieces = splitText(textToSend);
      const describe = (err: unknown) =>
        err instanceof Error ? err.message : "Translation failed";
      try {
        await streamTranslation(
          pieces,
          targetLanguage,
          sourceLanguage,
          {
            onSource: (source) => {
              if (!signal.aborted) setDetectedSource(source);
            },
            onProgress: (translation) => {
              if (!signal.aborted) setTranslatedText(translation);
            },
          },
          signal,
        );
      } catch (streamError) {
        if (signal.aborted) return;
        if (streamError instanceof IncompleteTranslationError) {
          // Asking again would end the same way
          setError(streamError.message);
          setIsLoading(false);
          return;
        }
        // Something in between may not support streaming, or the model stopped
        // partway. Ask once more, for the whole text.
        setTranslatedText("");
        try {
          const result = await translatePieces(
            pieces,
            targetLanguage,
            sourceLanguage,
            signal,
          );
          if (signal.aborted) return;
          setTranslatedText(result);
        } catch (err) {
          if (signal.aborted) return;
          setError(describe(err));
        }
      }
      if (!signal.aborted) setIsLoading(false);
    };

    // Nobody types into an approved text, so there is nothing to wait for
    const timer = setTimeout(translate, scanFirst ? 0 : debounceMs);

    // Runs on any change to the text or languages, which makes whatever is
    // still on its way out of date
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
    // `approved`: approving the same text again translates it again
  }, [textToSend, approved, scanFirst, sourceLanguage, targetLanguage, debounceMs]);

  const stop = useCallback(() => {
    controllerRef.current?.abort();
    setIsLoading(false);
  }, []);

  const withdrawApproval = useCallback(() => setApproved(null), []);

  const approve = useCallback(
    (original: string, safeText: string) => setApproved({ original, safeText }),
    [],
  );

  const swap = useCallback(() => {
    if (!sourceLanguage) return; // can't swap if source is auto-detect

    setSourceLanguage(targetLanguage);
    setTargetLanguage(sourceLanguage);
    // Without a finished translation, keep what the user typed
    if (translatedText && !isLoading) {
      setSourceText(translatedText);
      setTranslatedText("");
    }
  }, [sourceLanguage, targetLanguage, translatedText, isLoading]);

  return {
    sourceText,
    setSourceText,
    translatedText,
    sourceLanguage,
    setSourceLanguage,
    targetLanguage,
    setTargetLanguage,
    detectedSource,
    isLoading,
    error,
    swap,
    stop,
    approve,
    withdrawApproval,
  };
}
