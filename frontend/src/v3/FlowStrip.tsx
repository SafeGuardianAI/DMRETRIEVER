import { ArrowRight, Youtube, Rss, Newspaper, MessageCircle, Cloud, Send, Facebook, Globe } from "lucide-react";
import { freshnessColor, freshnessLabel, type Report, type Selection, type Snapshot } from "./api";
import type { ReactNode } from "react";

// design doc zone 1: the pipeline drawn AS a flow — ingest lanes (count +
// freshness dot + setup state in place) chained into store → located →
// pending → verified → export. Merges app_v3's source-mix chart, freshness
// footer and setup notices into one Gestalt-connected figure.

const LANE_ICONS: Record<string, ReactNode> = {
  gdelt: <Newspaper width={13} height={13} />,
  reliefweb: <Globe width={13} height={13} />,
  rss: <Rss width={13} height={13} />,
  youtube: <Youtube width={13} height={13} />,
  bluesky: <Cloud width={13} height={13} />,
  mastodon: <MessageCircle width={13} height={13} />,
  telegram: <Send width={13} height={13} />,
  facebook: <Facebook width={13} height={13} />,
};

export function FlowStrip({
  snapshot, reports, selection, setSelection,
}: {
  snapshot: Snapshot;
  reports: Report[]; // window-filtered only — lanes ARE the source dimension
  selection: Selection;
  setSelection: (p: Partial<Selection>) => void;
}) {
  const bySource: Record<string, number> = {};
  for (const r of reports) bySource[r.source] = (bySource[r.source] ?? 0) + 1;

  const located = reports.filter((r) => r.district || r.placement === "exact").length;
  const pending = reports.filter((r) => r.state === "pending").length;
  const verified = reports.filter((r) => r.state === "verified").length;

  return (
    <div className="panel v3-flow">
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">Signal flow</span>
          <span className="panel-sub">
            ingest → store → locate → triage → verify · click a lane to filter
          </span>
        </div>
        <span className="panel-act mono">
          {snapshot.watchlist_rows} watchlist rows
        </span>
      </div>
      <div className="v3-flow-body">
        <div className="v3-lanes">
          {snapshot.lanes.map((lane) => {
            const n = bySource[lane.key] ?? 0;
            const active = selection.source === lane.key;
            return (
              <button
                key={lane.key}
                className={`v3-lane ${active ? "active" : ""} ${lane.setup.status}`}
                onClick={() =>
                  setSelection({ source: active ? null : lane.key })}
                title={lane.setup.fix ?? lane.setup.message}
              >
                <span className="v3-lane-ic">{LANE_ICONS[lane.key]}</span>
                <span className="v3-lane-name">{lane.key}</span>
                <span className="v3-lane-count mono">{n}</span>
                <span
                  className="v3-dot"
                  style={{ background: freshnessColor(lane.freshness_ts, lane.warn_after) }}
                  title={`last fetch: ${freshnessLabel(lane.freshness_ts)}`}
                />
                {lane.setup.status !== "ok" ? (
                  <span className={`v3-setup ${lane.setup.status}`}>
                    {lane.setup.status === "off" ? "✗" : "⚠"} {lane.setup.message}
                  </span>
                ) : (
                  <span className="v3-lane-fresh">{freshnessLabel(lane.freshness_ts)}</span>
                )}
              </button>
            );
          })}
        </div>

        <div className="v3-chain">
          <ChainNode label="store" value={reports.length} />
          <ArrowRight className="v3-arrow" width={14} height={14} />
          <ChainNode
            label="located"
            value={located}
            sub={reports.length ? `${Math.round((100 * located) / reports.length)}%` : ""}
          />
          <ArrowRight className="v3-arrow" width={14} height={14} />
          <ChainNode
            label="pending"
            value={pending}
            color="var(--warning)"
            onClick={() => setSelection({ state: selection.state === "pending" ? null : "pending" })}
            active={selection.state === "pending"}
          />
          <ArrowRight className="v3-arrow" width={14} height={14} />
          <ChainNode
            label="verified"
            value={verified}
            color="var(--success)"
            sub={`SAR ${freshnessLabel(snapshot.sar.freshness_ts)}`}
            onClick={() => setSelection({ state: selection.state === "verified" ? null : "verified" })}
            active={selection.state === "verified"}
          />
          <ArrowRight className="v3-arrow" width={14} height={14} />
          <ChainNode label="export" value={null} sub="CSV ↓ footer" />
        </div>
      </div>
    </div>
  );
}

function ChainNode({
  label, value, sub, color, onClick, active,
}: {
  label: string;
  value: number | null;
  sub?: string;
  color?: string;
  onClick?: () => void;
  active?: boolean;
}) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag className={`v3-node ${onClick ? "clickable" : ""} ${active ? "active" : ""}`}
      onClick={onClick}>
      <span className="v3-node-v mono" style={color ? { color } : undefined}>
        {value == null ? "—" : value}
      </span>
      <span className="v3-node-l">{label}</span>
      {sub ? <span className="v3-node-s">{sub}</span> : null}
    </Tag>
  );
}
