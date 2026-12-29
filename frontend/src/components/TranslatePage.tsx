import { useState, useRef, useEffect } from "react";
import { useTranslation } from "../hooks/useTranslation";
import { useImageTranslation } from "../hooks/useImageTranslation";
import { useDocumentTranslation } from "../hooks/useDocumentTranslation";
import { usePIIDetection } from "../hooks/usePIIDetection";
import { LanguageSelector } from "./LanguageSelector";
import { ImageTranslatePanel } from "./ImageTranslatePanel";
import { DocumentTranslatePanel } from "./DocumentTranslatePanel";
import { PIIReview, PIIStatus, PIIToggle } from "./PIIScan";
import { COMMON_LANGUAGES } from "../types";
import { describeSource } from "../utils/language";

type Tab = "text" | "image" | "document";

export function TranslatePage() {
  // Both live here, so that a tab doesn't come back with its scan switched off
  const textScan = usePIIDetection();
  const documentScan = usePIIDetection();

  const {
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
    detectedSource,
    approve,
    withdrawApproval,
  } = useTranslation({ scanFirst: textScan.isEnabled });

  const imageTranslation = useImageTranslation(targetLanguage, sourceLanguage);
  const documentTranslation = useDocumentTranslation(targetLanguage, sourceLanguage);

  const [activeTab, setActiveTab] = useState<Tab>("text");
  const [copied, setCopied] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Auto-grow textarea
  useEffect(() => {
    const el = textareaRef.current;
    if (el) {
      el.style.height = "auto";
      el.style.height = Math.max(160, el.scrollHeight) + "px";
    }
  }, [sourceText]);

  // What a scan found belongs to the text as it was
  const { reset: resetTextScan } = textScan;
  useEffect(() => resetTextScan(), [sourceText, resetTextScan]);

  const handleScan = async () => {
    const safeText = await textScan.scan(sourceText);
    if (safeText !== null) approve(sourceText, safeText);
  };

  const handleReviewed = async () => {
    const safeText = await textScan.redact(sourceText);
    if (safeText !== null) approve(sourceText, safeText);
  };

  const source = {
    text: detectedSource,
    image: imageTranslation.detectedSource,
    document: documentTranslation.detectedSource,
  }[activeTab];

  const handleCopy = async () => {
    if (translatedText) {
      await navigator.clipboard.writeText(translatedText);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const sourceLangName =
    sourceLanguage === undefined
      ? "AUTO-DETECT"
      : (
          COMMON_LANGUAGES.find((l) => l.code === sourceLanguage)?.name ??
          sourceLanguage
        ).toUpperCase();

  const targetLangName = (
    COMMON_LANGUAGES.find((l) => l.code === targetLanguage)?.name ??
    targetLanguage
  ).toUpperCase();

  return (
    <div
      className={`mx-auto px-4 py-6 flex flex-col gap-4 transition-all duration-300 ${
        activeTab === "text" ? "max-w-2xl" : "max-w-4xl"
      }`}
    >
      {/* Tab Bar */}
      <div className="glass rounded-2xl p-1.5 flex gap-1 shadow-glass">
        {(
          [
            { id: "text", label: "Text", disabled: false },
            { id: "image", label: "Image", disabled: false },
            { id: "document", label: "Document", disabled: false },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            data-testid={`tab-${tab.id}`}
            disabled={tab.disabled}
            onClick={() => !tab.disabled && setActiveTab(tab.id)}
            className={`
              flex-1 py-2.5 px-4 rounded-xl text-sm font-display font-medium
              transition-all duration-200
              ${
                activeTab === tab.id
                  ? "bg-gradient-to-r from-accent-cyan/10 to-accent-purple/10 text-white border border-accent-cyan/20 shadow-glow-cyan"
                  : tab.disabled
                    ? "text-slate-400/40 cursor-not-allowed"
                    : "text-slate-400 hover:text-slate-200 cursor-pointer"
              }
            `}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Language Bar */}
      <div className="flex flex-col items-center gap-2">
        <div className="flex items-center gap-2 justify-center">
          <LanguageSelector
            value={sourceLanguage}
            onChange={setSourceLanguage}
            showAutoDetect
            label="From"
            variant="source"
            testId="source-language-selector"
          />

          {/* Swap button */}
          <button
            data-testid="swap-languages"
            onClick={swap}
            disabled={!sourceLanguage}
            className="
              w-9 h-9 rounded-full glass flex items-center justify-center
              text-slate-400 hover:text-white
              disabled:opacity-30 disabled:cursor-not-allowed
              transition-all duration-200 hover:bg-white/5 shrink-0
            "
            title="Swap languages"
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M7 16V4m0 0L3 8m4-4l4 4" />
              <path d="M17 8v12m0 0l4-4m-4 4l-4-4" />
            </svg>
          </button>

          <LanguageSelector
            value={targetLanguage}
            onChange={(code) => code && setTargetLanguage(code)}
            label="To"
            variant="target"
            testId="target-language-selector"
          />
        </div>

        {source && sourceLanguage === undefined && (
          <span
            data-testid="detected-language"
            role="status"
            className={`text-xs font-medium ${source.detected ? "text-accent-cyan/80" : "text-amber-300"}`}
          >
            {describeSource(source)}
          </span>
        )}

        {/* Auto-detecting status (image mode only) */}
        {activeTab === "image" &&
          imageTranslation.isProcessing &&
          sourceLanguage === undefined && (
            <span className="text-xs font-medium text-accent-cyan/80">
              Auto-detecting language...
            </span>
          )}
      </div>

      {/* Content */}
      {activeTab === "text" && (
        <div className="glass rounded-3xl shadow-glass overflow-hidden">
          {/* Source half */}
          <div className="relative p-5 min-h-[180px]">
            {/* Source language label */}
            <div className="flex items-center justify-between mb-3">
              <span className="text-[11px] font-display font-medium tracking-[0.15em] text-accent-cyan uppercase">
                {sourceLangName}
              </span>

              {/* Clear button */}
              {sourceText.length > 0 && (
                <button
                  onClick={() => setSourceText("")}
                  className="text-slate-500 hover:text-slate-300 transition-colors"
                  title="Clear"
                >
                  <svg
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <line x1="18" y1="6" x2="6" y2="18" />
                    <line x1="6" y1="6" x2="18" y2="18" />
                  </svg>
                </button>
              )}
            </div>

            {/* Textarea */}
            <textarea
              ref={textareaRef}
              data-testid="source-textarea"
              value={sourceText}
              onChange={(e) => setSourceText(e.target.value)}
              placeholder="Type or paste text to translate..."
              // Some browsers check spelling, or keep what was typed, elsewhere
              spellCheck={false}
              autoComplete="off"
              className="
                w-full bg-transparent resize-none text-[17px] leading-relaxed
                text-white placeholder:text-slate-600
                focus:outline-none min-h-[120px]
              "
            />

            {/* Char count */}
            <div
              data-testid="char-count"
              className="text-right text-[11px] text-slate-400/60 font-display mt-1"
            >
              {sourceText.length.toLocaleString("en-US")} characters
            </div>

            <div className="flex flex-col gap-3 mt-3">
              <PIIToggle pii={textScan} onChange={withdrawApproval} />

              {textScan.isEnabled && textScan.needsReview && (
                <PIIReview pii={textScan} onConfirm={handleReviewed} />
              )}

              <PIIStatus pii={textScan} />

              {textScan.isEnabled &&
                !textScan.needsReview &&
                !textScan.isDetecting &&
                !isLoading &&
                sourceText.trim() && (
                  <button
                    data-testid="scan-button"
                    onClick={handleScan}
                    disabled={textScan.target?.isAllowed === false}
                    className="w-full py-2.5 rounded-xl bg-gradient-to-r from-accent-cyan to-accent-purple text-white text-sm font-display font-semibold hover:brightness-110 disabled:opacity-40 disabled:cursor-not-allowed transition-all"
                  >
                    Scan & Translate
                  </button>
                )}
            </div>
          </div>

          {/* Gradient divider */}
          <div className="relative h-px">
            <div className="absolute inset-0 bg-gradient-to-r from-transparent via-white/10 to-transparent" />
            <div className="absolute inset-0 shadow-glow-purple" />
          </div>

          {/* Target half */}
          <div className="relative p-5 min-h-[180px]">
            {/* Target language label */}
            <div className="flex items-center justify-between mb-3">
              <span className="text-[11px] font-display font-medium tracking-[0.15em] text-accent-purple/90 uppercase">
                {targetLangName}
              </span>
            </div>

            {/* Translation output */}
            <div
              data-testid="translation-output"
              aria-busy={isLoading}
              className="min-h-[120px]"
            >
              {error && (
                <div
                  data-testid="error-message"
                  role="alert"
                  className="text-red-400 text-sm mb-3"
                >
                  {error}
                </div>
              )}
              {translatedText ? (
                <p className="text-[17px] leading-relaxed text-white whitespace-pre-wrap break-words">
                  {translatedText}
                  {isLoading && (
                    <span className="inline-block w-0.5 h-5 ml-0.5 align-text-bottom bg-accent-purple animate-pulse" />
                  )}
                </p>
              ) : isLoading ? (
                <div
                  data-testid="loading-indicator"
                  className="flex items-center gap-2.5 text-slate-400"
                >
                  <div className="w-4 h-4 border-2 border-accent-purple border-t-transparent rounded-full animate-spin" />
                  <span className="text-sm font-display">Translating...</span>
                </div>
              ) : !error && (
                <p className="text-[17px] leading-relaxed text-slate-600">
                  {textScan.isEnabled
                    ? "Nothing is translated until you scan the text"
                    : "Translation will appear here"}
                </p>
              )}
            </div>

            {isLoading && (
              <div className="flex justify-end mt-3">
                <button
                  data-testid="stop-button"
                  onClick={stop}
                  className="
                    flex items-center gap-1.5 px-3.5 py-2 rounded-xl
                    text-slate-300 border border-white/10
                    hover:bg-white/5 transition-all duration-200
                    text-xs font-display font-medium
                  "
                >
                  <span className="w-2.5 h-2.5 rounded-sm bg-current" />
                  Stop
                </button>
              </div>
            )}

            {/* Copy button */}
            {translatedText && !isLoading && (
              <div className="flex justify-end mt-3">
                <button
                  data-testid="copy-button"
                  onClick={handleCopy}
                  className="
                    flex items-center gap-1.5 px-3.5 py-2 rounded-xl
                    bg-accent-purple/10 text-accent-purple
                    border border-accent-purple/20
                    hover:bg-accent-purple/15 transition-all duration-200
                    text-xs font-display font-medium
                  "
                  title="Copy translation"
                >
                  {copied ? (
                    <>
                      <svg
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                      Copied
                    </>
                  ) : (
                    <>
                      <svg
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <rect
                          x="9"
                          y="9"
                          width="13"
                          height="13"
                          rx="2"
                          ry="2"
                        />
                        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                      </svg>
                      Copy
                    </>
                  )}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {activeTab === "image" && (
        <ImageTranslatePanel
          imageFile={imageTranslation.imageFile}
          imagePreview={imageTranslation.imagePreview}
          translatedText={imageTranslation.translatedText}
          textType={imageTranslation.textType}
          isProcessing={imageTranslation.isProcessing}
          error={imageTranslation.error}
          handleFileSelect={imageTranslation.handleFileSelect}
          removeImage={imageTranslation.removeImage}
        />
      )}

      {activeTab === "document" && (
        <DocumentTranslatePanel {...documentTranslation} pii={documentScan} />
      )}
    </div>
  );
}
