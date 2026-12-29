import { useState, useEffect, useCallback, useRef } from "react";
import { streamTranslation, translateText } from "../services/api";

interface UseTranslationOptions {
  debounceMs?: number;
}

interface UseTranslationReturn {
  sourceText: string;
  setSourceText: (text: string) => void;
  translatedText: string;
  sourceLanguage: string | undefined;
  setSourceLanguage: (lang: string | undefined) => void;
  targetLanguage: string;
  setTargetLanguage: (lang: string) => void;
  /** True until the translation is complete; `translatedText` grows meanwhile. */
  isLoading: boolean;
  error: string | null;
  swap: () => void;
  /** Cancels the translation, and keeps what has arrived of it. */
  stop: () => void;
}

export function useTranslation(
  options: UseTranslationOptions = {},
): UseTranslationReturn {
  const { debounceMs = 500 } = options;

  const [sourceText, setSourceText] = useState("");
  const [translatedText, setTranslatedText] = useState("");
  const [sourceLanguage, setSourceLanguage] = useState<string | undefined>(
    undefined,
  );
  const [targetLanguage, setTargetLanguage] = useState("es");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const controllerRef = useRef<AbortController>(undefined);

  useEffect(() => {
    if (!sourceText.trim()) {
      setTranslatedText("");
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
      try {
        let received = "";
        await streamTranslation(
          sourceText,
          targetLanguage,
          sourceLanguage,
          (delta) => {
            if (signal.aborted) return;
            received += delta;
            setTranslatedText(received);
          },
          signal,
        );
      } catch {
        if (signal.aborted) return;
        // Something in between may not support streaming, or the model stopped
        // partway. Ask once more, for the whole text.
        setTranslatedText("");
        try {
          const result = await translateText(
            [sourceText],
            targetLanguage,
            sourceLanguage,
            signal,
          );
          if (signal.aborted) return;
          setTranslatedText(result[0] ?? "");
        } catch (err) {
          if (signal.aborted) return;
          setError(err instanceof Error ? err.message : "Translation failed");
        }
      }
      if (!signal.aborted) setIsLoading(false);
    };

    const timer = setTimeout(translate, debounceMs);

    // Runs on any change to the text or languages, which makes whatever is
    // still on its way out of date
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [sourceText, sourceLanguage, targetLanguage, debounceMs]);

  const stop = useCallback(() => {
    controllerRef.current?.abort();
    setIsLoading(false);
  }, []);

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
    isLoading,
    error,
    swap,
    stop,
  };
}
