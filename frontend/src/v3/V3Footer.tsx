import { useState } from "react";
import { Download, ChevronDown, ChevronUp } from "lucide-react";
import type { Report, Selection, Snapshot } from "./api";

// design doc zone 4: REB compliance, selection-aware export, and the
// missing-data expander (honesty principle: missing ≠ zero, every absent
// artefact is named).

const REB_COLORS: Record<string, string> = {
  approved: "var(--success)",
  amendment_pending: "var(--warning)",
  expired: "var(--danger)",
  unknown: "var(--text-muted)",
};

export function V3Footer({
  snapshot, filtered, selection,
}: {
  snapshot: Snapshot;
  filtered: Report[];
  selection: Selection;
}) {
  const [showMissing, setShowMissing] = useState(false);

  const exportCsv = () => {
    const head = "report_id,date,district,source_platform,sar_check,verification_state";
    const esc = (v: string | null) => `"${(v ?? "").replace(/"/g, '""')}"`;
    const rows = filtered.map((r) =>
      [esc(r.id), esc(r.date), esc(r.district), esc(r.source), esc(r.sar), esc(r.state)].join(","));
    const blob = new Blob([[head, ...rows].join("\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    const parts = ["reports"];
    if (selection.district) parts.push(selection.district);
    if (selection.source) parts.push(selection.source);
    if (selection.state) parts.push(selection.state);
    a.download = `${parts.join("_")}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  return (
    <div className="panel v3-footer">
      <div className="v3-footer-row">
        <div className="v3-footer-cell">
          <span className="label">Compliance</span>
          <span className="v3-badge"
            style={{ background: REB_COLORS[snapshot.reb_state] ?? "var(--text-muted)" }}>
            REB: {snapshot.reb_state}
          </span>
        </div>
        <div className="v3-footer-cell">
          <span className="label">Export · respects active filters</span>
          <button className="v3-act link" onClick={exportCsv} disabled={filtered.length === 0}>
            <Download width={11} height={11} /> Reports CSV ({filtered.length})
          </button>
        </div>
        <div className="v3-footer-cell grow">
          {snapshot.missing_data.length > 0 && (
            <button className="v3-missing-toggle"
              onClick={() => setShowMissing(!showMissing)}>
              {showMissing ? <ChevronUp width={11} height={11} /> : <ChevronDown width={11} height={11} />}
              Missing data ({snapshot.missing_data.length})
            </button>
          )}
        </div>
      </div>
      {showMissing && (
        <ul className="v3-missing-list">
          {snapshot.missing_data.map((m, i) => <li key={i}>{m}</li>)}
        </ul>
      )}
    </div>
  );
}
