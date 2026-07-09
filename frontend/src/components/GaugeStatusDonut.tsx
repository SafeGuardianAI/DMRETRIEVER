import type { Overview } from "../lib/api";

// The design's "evacuation donut", repurposed to REAL data: the live Flood Hub
// gauge-status mix near the event (flooding / elevated / normal). No fabricated
// evacuation numbers — this is what the backend actually knows.
const SZ = 84, R = 34, C = 2 * Math.PI * R;

interface Seg { label: string; count: number; color: string; }

export function GaugeStatusDonut({ ov }: { ov: Overview }) {
  const c = ov.severity_counts || {};
  const flooding = (c.SEVERE || 0) + (c.EXTREME || 0);
  const elevated = c.ABOVE_NORMAL || 0;
  const normal = c.NO_FLOODING || 0;
  const unknown = c.UNKNOWN || 0;
  const total = Math.max(1, flooding + elevated + normal + unknown);

  const segs: Seg[] = [
    { label: "Flooding", count: flooding, color: "var(--danger)" },
    { label: "Elevated", count: elevated, color: "var(--warning)" },
    { label: "Normal", count: normal, color: "var(--success)" },
    { label: "Unknown", count: unknown, color: "var(--border-bright)" },
  ];
  const nominalPct = Math.round((normal / total) * 100);

  let off = 0;
  const circles = segs.map((s, i) => {
    const f = s.count / total;
    const el = (
      <circle key={i} cx={SZ / 2} cy={SZ / 2} r={R} fill="none" stroke={s.color}
        strokeWidth={10}
        strokeDasharray={`${(C * f).toFixed(2)} ${(C * (1 - f)).toFixed(2)}`}
        strokeDashoffset={(-off).toFixed(2)}
        strokeLinecap={i === 0 ? "round" : "butt"} />
    );
    off += C * f;
    return el;
  });

  return (
    <div className="panel" style={{ flex: "0 0 auto" }}>
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">Gauge Status</span>
        </div>
        <span className="panel-act" style={{ color: "var(--text-muted)" }}>
          {total} GAUGES
        </span>
      </div>
      <div className="evac">
        <div className="donut">
          <svg viewBox={`0 0 ${SZ} ${SZ}`} width={SZ} height={SZ}
            style={{ position: "absolute", inset: 0, transform: "rotate(-90deg)" }}>
            <circle cx={SZ / 2} cy={SZ / 2} r={R} fill="none" stroke="var(--deep)" strokeWidth={10} />
            {circles}
          </svg>
          <div className="pct">
            <b>{nominalPct}%</b>
            <span>Nominal</span>
          </div>
        </div>
        <div className="legend2">
          {segs.filter((s) => s.count > 0 || s.label === "Normal").map((s) => (
            <div className="l2r" key={s.label}>
              <span className="dot" style={{ background: s.color }} />
              <span className="nm">{s.label}</span>
              <span className="n">{s.count.toLocaleString()}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
