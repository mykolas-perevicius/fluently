import { useState, useEffect, useCallback } from "react";
import { translateText } from "../services/api";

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
  isLoading: boolean;
  error: string | null;
  swap: () => void;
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

  useEffect(() => {
    if (!sourceText.trim()) {
      setTranslatedText("");
      setError(null);
      setIsLoading(false);
      return;
    }

    const controller = new AbortController();

    const translate = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const result = await translateText(
          [sourceText],
          targetLanguage,
          sourceLanguage,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setTranslatedText(result[0] ?? "");
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Translation failed");
      }
      setIsLoading(false);
    };

    const timer = setTimeout(translate, debounceMs);

    // Runs on any change to the text or languages, which makes whatever is
    // still on its way out of date
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [sourceText, sourceLanguage, targetLanguage, debounceMs]);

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
  };
}
