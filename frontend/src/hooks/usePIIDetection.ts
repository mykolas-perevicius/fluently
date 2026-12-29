import { useState, useCallback, useRef } from "react";
import { detectPII, redactPII } from "../services/api";
import type { PIIEntity, RedactionStrategy } from "../types";

export interface PIIDetectionState {
  isEnabled: boolean;
  setIsEnabled: (v: boolean) => void;
  isDetecting: boolean;
  entities: PIIEntity[];
  /** The last scan was incomplete, so `entities` may lack names. */
  isDegraded: boolean;
  selectedEntities: PIIEntity[];
  toggleEntity: (index: number) => void;
  selectAll: () => void;
  deselectAll: () => void;
  strategy: RedactionStrategy;
  setStrategy: (s: RedactionStrategy) => void;
  redactedText: string | null;
  error: string | null;
  /** Resolves to null if the scan failed (see `error`) or was reset meanwhile. */
  detect: (text: string) => Promise<{ entities: PIIEntity[]; degraded: boolean } | null>;
  /** Resolves to null if redaction failed (see `error`) or was reset meanwhile. */
  redact: (text: string) => Promise<string | null>;
  reset: () => void;
}

function describe(step: string, err: unknown): string {
  const reason = err instanceof Error ? err.message : "unknown error";
  return `${step} failed, so nothing was translated: ${reason}`;
}

export function usePIIDetection(): PIIDetectionState {
  const [isEnabled, setIsEnabled] = useState(false);
  const [isDetecting, setIsDetecting] = useState(false);
  const [entities, setEntities] = useState<PIIEntity[]>([]);
  const [isDegraded, setIsDegraded] = useState(false);
  const [selectedIndices, setSelectedIndices] = useState<Set<number>>(new Set());
  const [strategy, setStrategy] = useState<RedactionStrategy>("mask");
  const [redactedText, setRedactedText] = useState<string | null>(null);

  const selectedEntities = entities.filter((_, i) => selectedIndices.has(i));

  const toggleEntity = useCallback(
    (index: number) => {
      setSelectedIndices((prev) => {
        const next = new Set(prev);
        if (next.has(index)) {
          next.delete(index);
        } else {
          next.add(index);
        }
        return next;
      });
    },
    [],
  );

  const selectAll = useCallback(() => {
    setSelectedIndices(new Set(entities.map((_, i) => i)));
  }, [entities]);

  const deselectAll = useCallback(() => {
    setSelectedIndices(new Set());
  }, []);

  const [error, setError] = useState<string | null>(null);
  const runRef = useRef(0);

  const detect = useCallback(async (text: string) => {
    const run = ++runRef.current;
    setIsDetecting(true);
    setEntities([]);
    setIsDegraded(false);
    setSelectedIndices(new Set());
    setRedactedText(null);
    setError(null);
    try {
      const scan = await detectPII(text);
      if (run !== runRef.current) return null;
      setEntities(scan.entities);
      setIsDegraded(scan.degraded);
      // Auto-select all entities by default
      setSelectedIndices(new Set(scan.entities.map((_, i) => i)));
      return scan;
    } catch (err) {
      if (run === runRef.current) setError(describe("PII scan", err));
      return null;
    } finally {
      if (run === runRef.current) setIsDetecting(false);
    }
  }, []);

  const redact = useCallback(
    async (text: string) => {
      if (selectedEntities.length === 0) return text;

      const run = ++runRef.current;
      setError(null);
      try {
        const redacted = (await redactPII(text, selectedEntities, strategy)).redacted_text;
        if (run !== runRef.current) return null;
        setRedactedText(redacted);
        return redacted;
      } catch (err) {
        if (run === runRef.current) setError(describe("Redaction", err));
        return null;
      }
    },
    [selectedEntities, strategy],
  );

  const reset = useCallback(() => {
    runRef.current++;
    setEntities([]);
    setIsDegraded(false);
    setSelectedIndices(new Set());
    setRedactedText(null);
    setError(null);
    setIsDetecting(false);
  }, []);

  return {
    isEnabled,
    setIsEnabled,
    isDetecting,
    entities,
    isDegraded,
    selectedEntities,
    toggleEntity,
    selectAll,
    deselectAll,
    strategy,
    setStrategy,
    redactedText,
    error,
    detect,
    redact,
    reset,
  };
}
