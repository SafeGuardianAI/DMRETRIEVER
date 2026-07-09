import { useMemo, useState } from "react";
import { STATE_COLOR, type Report, type Selection } from "./api";

// design doc zone 3: progressive disclosure — sustained-attention material,
// below the fold. Two tabs: a recent-activity feed and a by-source rollup.

export function ActivityTabs({
  reports, setSelection,
}: {
  reports: Report[];
  setSelection: (p: Partial<Selection>) => void;
}) {
  const [tab, setTab] = useState<"recent" | "sources">("recent");

  const bySource = useMemo(() => {
    const m: Record<string, { n: number; verified: number }> = {};
    for (const r of reports) {
      m[r.source] = m[r.source] ?? { n: 0, verified: 0 };
      m[r.source].n++;
      if (r.state === "verified") m[r.source].verified++;
    }
    return Object.entries(m).sort((a, b) => b[1].n - a[1].n);
  }, [reports]);

  const maxN = Math.max(1, ...bySource.map(([, v]) => v.n));

  return (
    <div className="panel">
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">Activity &amp; evidence</span>
          <span className="panel-sub">respects the active filters</span>
        </div>
        <div className="v3-boundary">
          <button className={`v3-chip ${tab === "recent" ? "on" : ""}`}
            onClick={() => setTab("recent")}>Recent activity</button>
          <button className={`v3-chip ${tab === "sources" ? "on" : ""}`}
            onClick={() => setTab("sources")}>By source</button>
        </div>
      </div>
      <div className="panel-body v3-activity">
        {tab === "recent" ? (
          reports.length === 0 ? (
            <div className="empty">No activity under the current filters.</div>
          ) : (
            <div className="v3-feed">
              {reports.slice(0, 25).map((r) => (
                <div key={r.id} className="v3-feed-row">
                  <span className="v3-feed-dot" style={{ background: STATE_COLOR[r.state] }} />
                  <span className="mono v3-feed-when">
                    {r.date ? r.date.slice(0, 10) : "—"}
                  </span>
                  <span className="mono v3-feed-src">{r.source}</span>
                  {r.url ? (
                    <a href={r.url} target="_blank" rel="noreferrer" className="v3-feed-title">
                      {r.title.slice(0, 110) || "(untitled)"}
                    </a>
                  ) : (
                    <span className="v3-feed-title">{r.title.slice(0, 110)}</span>
                  )}
                </div>
              ))}
            </div>
          )
        ) : bySource.length === 0 ? (
          <div className="empty">No reports under the current filters.</div>
        ) : (
          <table className="v3-srctable">
            <thead>
              <tr><th>source</th><th>reports</th><th></th><th>verified</th></tr>
            </thead>
            <tbody>
              {bySource.map(([src, v]) => (
                <tr key={src} className="clickable"
                  onClick={() => setSelection({ source: src })}>
                  <td className="mono">{src}</td>
                  <td className="mono">{v.n}</td>
                  <td className="v3-srcbar">
                    <span style={{ width: `${(100 * v.n) / maxN}%` }} />
                  </td>
                  <td className="mono" style={{ color: "var(--success)" }}>{v.verified}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
