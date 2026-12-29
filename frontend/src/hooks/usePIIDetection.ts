import { useState, useCallback, useEffect, useMemo, useRef } from "react";
import { detectPII, redactPII, scanStatus } from "../services/api";
import type { PIIEntity, RedactionStrategy } from "../types";

/** The same finding in one or more places. */
export interface PIIGroup {
  key: string;
  type: string;
  value: string;
  uncertain: boolean;
  confidence: number;
  count: number;
}

/** Where the scan sends the original text. Null until the server has said. */
export interface ScanTarget {
  isLocal: boolean;
  isAllowed: boolean;
}

export interface PIIDetectionState {
  isEnabled: boolean;
  setIsEnabled: (v: boolean) => void;
  target: ScanTarget | null;
  isDetecting: boolean;
  /** There are findings to look at, or the scan was incomplete. */
  needsReview: boolean;
  groups: PIIGroup[];
  /** The last scan was incomplete, so `groups` may lack names. */
  isDegraded: boolean;
  isSelected: (group: PIIGroup) => boolean;
  selectedCount: number;
  toggle: (group: PIIGroup) => void;
  selectAll: () => void;
  deselectAll: () => void;
  strategy: RedactionStrategy;
  setStrategy: (s: RedactionStrategy) => void;
  /** What was sent for translation, once a scan has been approved. */
  approvedText: string | null;
  error: string | null;
  /**
   * Resolves to the text if there is nothing to redact, and to null if the scan
   * failed (see `error`), needs a review, or was reset meanwhile.
   */
  scan: (text: string) => Promise<string | null>;
  /** Resolves to null if redaction failed (see `error`) or was reset meanwhile. */
  redact: (text: string) => Promise<string | null>;
  reset: () => void;
}

function describe(step: string, err: unknown): string {
  const reason = err instanceof Error ? err.message : "unknown error";
  return `${step} failed, so nothing was translated: ${reason}`;
}

const keyOf = (e: PIIEntity) => JSON.stringify([e.type, e.value, !!e.uncertain]);

export function usePIIDetection(): PIIDetectionState {
  const [isEnabled, setEnabled] = useState(false);
  const [target, setTarget] = useState<ScanTarget | null>(null);
  const [isDetecting, setIsDetecting] = useState(false);
  const [needsReview, setNeedsReview] = useState(false);
  const [entities, setEntities] = useState<PIIEntity[]>([]);
  const [isDegraded, setIsDegraded] = useState(false);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [strategy, setStrategy] = useState<RedactionStrategy>("mask");
  const [approvedText, setApprovedText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const runRef = useRef(0);

  useEffect(() => {
    if (!isEnabled) return;
    let cancelled = false;
    scanStatus()
      .then((s) => {
        if (!cancelled) {
          setTarget({ isLocal: s.model_is_local, isAllowed: s.scan_allowed });
        }
      })
      .catch(() => {
        // The server refuses a scan it shouldn't do in any case
        if (!cancelled) setTarget(null);
      });
    return () => {
      cancelled = true;
    };
  }, [isEnabled]);

  const groups = useMemo(() => {
    const byKey = new Map<string, PIIGroup>();
    for (const e of entities) {
      const key = keyOf(e);
      const group = byKey.get(key);
      if (group) {
        group.count++;
      } else {
        const { type, value, confidence } = e;
        byKey.set(key, { key, type, value, confidence, uncertain: !!e.uncertain, count: 1 });
      }
    }
    return [...byKey.values()];
  }, [entities]);

  const isSelected = useCallback((group: PIIGroup) => selected.has(group.key), [selected]);

  const toggle = useCallback((group: PIIGroup) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (!next.delete(group.key)) next.add(group.key);
      return next;
    });
  }, []);

  const selectAll = useCallback(() => setSelected(new Set(entities.map(keyOf))), [entities]);
  const deselectAll = useCallback(() => setSelected(new Set()), []);

  const reset = useCallback(() => {
    runRef.current++;
    setIsDetecting(false);
    setNeedsReview(false);
    setEntities([]);
    setIsDegraded(false);
    setSelected(new Set());
    setApprovedText(null);
    setError(null);
  }, []);

  const setIsEnabled = useCallback(
    (on: boolean) => {
      setEnabled(on);
      reset();
    },
    [reset],
  );

  const scan = useCallback(
    async (text: string) => {
      reset();
      const run = runRef.current;
      setIsDetecting(true);
      try {
        const found = await detectPII(text);
        if (run !== runRef.current) return null;
        setIsDetecting(false);
        // Anything but a plain "false" counts as an incomplete scan
        const degraded = found.degraded !== false;
        setEntities(found.entities);
        setIsDegraded(degraded);
        // Everything is ticked until the user says otherwise
        setSelected(new Set(found.entities.map(keyOf)));
        if (degraded || found.entities.length > 0) {
          setNeedsReview(true);
          return null;
        }
        setApprovedText(text);
        return text;
      } catch (err) {
        if (run === runRef.current) {
          setIsDetecting(false);
          setError(describe("PII scan", err));
        }
        return null;
      }
    },
    [reset],
  );

  const redact = useCallback(
    async (text: string) => {
      const run = ++runRef.current;
      setError(null);
      const chosen = entities.filter((e) => selected.has(keyOf(e)));
      try {
        const redacted =
          chosen.length === 0
            ? text
            : (await redactPII(text, chosen, strategy)).redacted_text;
        if (run !== runRef.current) return null;
        setNeedsReview(false);
        setApprovedText(redacted);
        return redacted;
      } catch (err) {
        if (run === runRef.current) setError(describe("Redaction", err));
        return null;
      }
    },
    [entities, selected, strategy],
  );

  return {
    isEnabled,
    setIsEnabled,
    target,
    isDetecting,
    needsReview,
    groups,
    isDegraded,
    isSelected,
    selectedCount: entities.filter((e) => selected.has(keyOf(e))).length,
    toggle,
    selectAll,
    deselectAll,
    strategy,
    setStrategy,
    approvedText,
    error,
    scan,
    redact,
    reset,
  };
}
