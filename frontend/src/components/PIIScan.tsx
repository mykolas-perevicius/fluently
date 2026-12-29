import type { PIIDetectionState, ScanTarget } from "../hooks/usePIIDetection";

const STRATEGY_OPTIONS = [
  { value: "mask" as const, label: "Mask ([EMAIL])" },
  { value: "asterisk" as const, label: "Asterisk (****)" },
  { value: "synthetic" as const, label: "Synthetic (fake data)" },
];

function explain(target: ScanTarget | null): { text: string; isWarning: boolean } {
  if (target && !target.isAllowed) {
    return {
      isWarning: true,
      text:
        "The scan is off. Your AI model is on another computer, and the scan would send it " +
        "the original text. Setting ALLOW_REMOTE_SCAN=true on the server allows that.",
    };
  }
  if (target && !target.isLocal) {
    return {
      isWarning: true,
      text:
        "Your AI model is on another computer. The scan sends it the original text, " +
        "names included. The translation gets only what you approve.",
    };
  }
  return {
    isWarning: false,
    text:
      "The AI model on this computer reads the original text to find names and addresses. " +
      "What you tick is replaced before translation. The scan can miss things.",
  };
}

/** The switch, and what turning it on means. */
export function PIIToggle({ pii, onChange }: {
  pii: PIIDetectionState;
  onChange?: (on: boolean) => void;
}) {
  const { text, isWarning } = explain(pii.target);
  return (
    <div className="flex flex-col gap-2">
      <button
        type="button"
        role="switch"
        aria-checked={pii.isEnabled}
        onClick={() => {
          pii.setIsEnabled(!pii.isEnabled);
          onChange?.(!pii.isEnabled);
        }}
        className="flex items-center gap-3 text-left"
      >
        <span
          className={`relative shrink-0 w-10 h-5 rounded-full transition-colors duration-200 ${
            pii.isEnabled ? "bg-accent-cyan" : "bg-[#374151]"
          }`}
        >
          <span
            className={`absolute left-0 top-0.5 w-4 h-4 rounded-full bg-white transition-transform duration-200 ${
              pii.isEnabled ? "translate-x-[22px]" : "translate-x-0.5"
            }`}
          />
        </span>
        <span className="text-sm text-slate-300 font-display">
          Scan for personal data first
        </span>
      </button>
      {pii.isEnabled && (
        <p
          data-testid="scan-explanation"
          className={`text-xs leading-relaxed ${isWarning ? "text-amber-300" : "text-slate-400"}`}
        >
          {text}
        </p>
      )}
    </div>
  );
}

/** What the scan found, to tick or untick, and the button that goes on. */
export function PIIReview({ pii, onConfirm }: {
  pii: PIIDetectionState;
  onConfirm: () => void;
}) {
  return (
    <div data-testid="pii-review" className="rounded-xl bg-[#0D1117] border border-amber-500/20 p-4">
      <div className="flex items-center justify-between mb-3">
        <p className="text-xs font-display font-medium tracking-wider uppercase text-amber-400">
          Personal data found ({pii.groups.reduce((n, g) => n + g.count, 0)})
        </p>
        <div className="flex gap-2">
          {([["All", pii.selectAll], ["None", pii.deselectAll]] as const).map(([label, onClick]) => (
            <button
              key={label}
              onClick={onClick}
              className="text-xs px-2.5 py-1 rounded bg-[#1F2937] text-slate-400 hover:text-white transition-colors"
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {pii.isDegraded && (
        <p role="alert" className="text-sm text-amber-300 mb-3">
          Names may be missing from this scan. Check the text yourself before translating.
        </p>
      )}

      <div className="max-h-[220px] overflow-y-auto space-y-2 mb-3">
        {pii.groups.map((group) => (
          <label key={group.key} className="flex items-center gap-2 cursor-pointer text-sm">
            <input
              type="checkbox"
              checked={pii.isSelected(group)}
              onChange={() => pii.toggle(group)}
              className="shrink-0 rounded border-[#374151] bg-[#1F2937] text-accent-cyan focus:ring-accent-cyan/50"
            />
            <span className="shrink-0 px-1.5 py-0.5 text-[10px] rounded bg-amber-500/10 text-amber-400 font-medium uppercase">
              {group.type.replace(/_/g, " ")}
            </span>
            <span className="min-w-0 text-slate-300 truncate">{group.value}</span>
            {group.count > 1 && (
              <span className="shrink-0 text-xs text-slate-500">×{group.count}</span>
            )}
            {group.uncertain && (
              <span
                className="shrink-0 ml-auto text-xs text-slate-400"
                title="Holds a name that was found, or part of one. Untick it if it is something else."
              >
                maybe
              </span>
            )}
          </label>
        ))}
      </div>

      <div className="flex items-center gap-2 mb-3">
        <label className="text-xs text-slate-400 flex items-center gap-2">
          Replace with:
          <select
            value={pii.strategy}
            onChange={(e) => pii.setStrategy(e.target.value as typeof pii.strategy)}
            className="text-xs bg-[#1F2937] border border-[#374151] text-slate-300 rounded-lg px-2 py-1 focus:outline-none focus:border-accent-cyan/50"
          >
            {STRATEGY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </label>
      </div>

      <button
        onClick={onConfirm}
        className="w-full py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-orange-500 text-white text-sm font-display font-semibold hover:brightness-110 transition-all"
      >
        {pii.selectedCount === 0 ? "Translate Without Redacting" : "Redact & Translate"}
      </button>
    </div>
  );
}

/** How the scan is going, or what came of it. */
export function PIIStatus({ pii }: { pii: PIIDetectionState }) {
  if (pii.error) {
    return <p role="alert" className="text-red-400 text-sm">{pii.error}</p>;
  }
  if (pii.isDetecting) {
    return (
      <div className="flex items-center gap-2 text-slate-400">
        <div className="w-4 h-4 border-2 border-amber-500 border-t-transparent rounded-full animate-spin" />
        <span className="text-sm font-display">Scanning for personal data...</span>
      </div>
    );
  }
  if (pii.approvedText === null) return null;
  return (
    <details className="text-xs text-slate-400">
      <summary className="cursor-pointer">
        {pii.groups.length === 0 && !pii.isDegraded
          ? "The scan found nothing."
          : `${pii.selectedCount} of ${pii.groups.reduce((n, g) => n + g.count, 0)} replaced.`}{" "}
        See what was sent for translation
      </summary>
      <pre
        data-testid="sent-text"
        className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-words font-sans rounded-lg bg-[#0D1117] p-3"
      >
        {pii.approvedText}
      </pre>
    </details>
  );
}
