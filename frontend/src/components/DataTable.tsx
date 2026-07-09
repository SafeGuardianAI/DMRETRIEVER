import { ExternalLink } from "lucide-react";
import type { TableResp } from "../lib/api";

// Generic per-event data table (mirrors a Streamlit st.dataframe): renders the
// backend's column order with light per-column formatting.
const NUM_COLS = new Set(["score", "rank", "dist_km", "rows", "lat", "lon", "geo_filter_km"]);
const MONO_COLS = new Set([
  "published_at", "ran_at", "date", "domain", "country", "language",
  "video_id", "channel_id", "osm_id", "osm_type", "skill", "feature", "live_broadcast",
]);

function fmt(col: string, v: unknown): string {
  if (v == null) return "—";
  if (col === "score" && typeof v === "number") return v.toFixed(4);
  if (col === "dist_km" && typeof v === "number") return v.toFixed(2);
  if ((col === "lat" || col === "lon") && typeof v === "number") return v.toFixed(4);
  return String(v);
}

function Cell({ col, value }: { col: string; value: unknown }) {
  if (col === "url" && value) {
    return (
      <td className="mono">
        <a href={String(value)} target="_blank" rel="noreferrer">
          open <ExternalLink width={10} height={10} style={{ display: "inline", verticalAlign: "-1px" }} />
        </a>
      </td>
    );
  }
  if (col === "ok") {
    const yes = value === 1 || value === true || value === "1";
    return <td className={yes ? "ok-yes" : "ok-no"}>{yes ? "✓ ok" : "✗ fail"}</td>;
  }
  if (col === "title" || col === "name" || col === "name_en") {
    return <td className="title" title={String(value ?? "")}>{fmt(col, value)}</td>;
  }
  if (NUM_COLS.has(col)) return <td className="num">{fmt(col, value)}</td>;
  if (MONO_COLS.has(col)) return <td className="mono">{fmt(col, value)}</td>;
  return <td className="cell" title={String(value ?? "")}>{fmt(col, value)}</td>;
}

export interface TableAction {
  label: string; // e.g. "Run doc skill"
  onClick: () => void;
  busy: boolean;
  error?: string | null;
}

export function DataTable({
  title,
  subtitle,
  resp,
  emptyHint,
  action,
}: {
  title: string;
  subtitle?: string;
  resp: TableResp | null;
  emptyHint?: string;
  /** Optional per-event fetch trigger (runs the skill for the selected event). */
  action?: TableAction;
}) {
  const rows = resp?.rows ?? [];
  const cols = resp?.columns ?? [];
  const actionBtn = action && (
    <button
      className={"run-btn" + (action.busy ? " busy" : "")}
      onClick={action.onClick}
      disabled={action.busy}
      title="Fetch for the selected event (same as the CLI batch run)"
    >
      {action.busy ? "⟳ running…" : `▶ ${action.label}`}
    </button>
  );
  return (
    <div className="panel">
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">{title}</span>
          {subtitle && <span className="panel-sub">{subtitle}</span>}
        </div>
        <span className="panel-act" style={{ color: "var(--text-muted)", gap: 10 }}>
          {actionBtn}
          {resp?.count ?? 0} ROWS
        </span>
      </div>
      {action?.error && <div className="run-err">{action.error}</div>}
      {rows.length === 0 ? (
        <div className="empty">
          {emptyHint ?? "No rows for this event."}
          {action && !action.busy && (
            <div style={{ marginTop: 8 }}>{actionBtn}</div>
          )}
          {action?.busy && (
            <div style={{ marginTop: 8 }}>⟳ fetching — this can take a minute…</div>
          )}
        </div>
      ) : (
        <div className="dtable-wrap">
          <table className="dtable">
            <thead>
              <tr>{cols.map((c) => <th key={c}>{c.replace(/_/g, " ")}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  {cols.map((c) => <Cell key={c} col={c} value={r[c]} />)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
