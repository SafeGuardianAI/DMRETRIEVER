import { useSize } from "../lib/useSize";
import type { Hydrology } from "../lib/api";

// River-level line chart (ported from charts.js riverChart, generalised to the
// real discharge unit + dynamic scale + a data-driven alarm band).
export function RiverChart({ data }: { data: Hydrology }) {
  const { ref, w, h } = useSize<HTMLDivElement>();
  const vals = data.values;
  if (!vals.length) {
    return <div className="empty">No river-discharge data for this event.</div>;
  }
  const padB = 16, padT = 8, padR = 2, padL = 2;
  const max = Math.max(...vals, data.alarm ?? 0) * 1.12 || 1;
  const min = 0;
  const X = (i: number) => padL + (i / Math.max(1, vals.length - 1)) * (w - padL - padR);
  const Y = (v: number) => padT + (1 - (v - min) / (max - min)) * (h - padT - padB);

  let line = `M ${X(0)} ${Y(vals[0])}`;
  for (let i = 1; i < vals.length; i++) line += ` L ${X(i)} ${Y(vals[i])}`;
  const area = `${line} L ${X(vals.length - 1)} ${Y(min)} L ${X(0)} ${Y(min)} Z`;

  const grid = [0.25, 0.5, 0.75].map((f) => max * f);
  const first = data.dates[0]?.slice(5) ?? "";
  const last = data.dates[data.dates.length - 1]?.slice(5) ?? "";

  return (
    <div className="chart-host" ref={ref} style={{ height: 104 }}>
      <svg viewBox={`0 0 ${w} ${h}`} width="100%" height="100%" preserveAspectRatio="none">
        <defs>
          <linearGradient id="rl-area" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="rgba(248,81,73,.35)" />
            <stop offset="100%" stopColor="rgba(88,166,255,.02)" />
          </linearGradient>
          <linearGradient id="rl-line" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#58a6ff" />
            <stop offset="60%" stopColor="#f0883e" />
            <stop offset="100%" stopColor="#f85149" />
          </linearGradient>
        </defs>
        {grid.map((v, i) => (
          <line key={i} x1={padL} y1={Y(v)} x2={w - padR} y2={Y(v)} stroke="#21283b" strokeWidth={0.8} />
        ))}
        {data.alarm != null && (
          <>
            <line x1={padL} y1={Y(data.alarm)} x2={w - padR} y2={Y(data.alarm)}
              stroke="rgba(248,81,73,.6)" strokeWidth={1} strokeDasharray="4 3" />
            <text x={w - padR} y={Y(data.alarm) - 3} textAnchor="end" className="ax-lbl"
              fill="rgba(248,81,73,.8)">{`ALARM ${data.alarm} ${data.unit}`}</text>
          </>
        )}
        <path d={area} fill="url(#rl-area)" />
        <path d={line} fill="none" stroke="url(#rl-line)" strokeWidth={2.2}
          strokeLinejoin="round" strokeLinecap="round" />
        <circle cx={X(vals.length - 1)} cy={Y(vals[vals.length - 1])} r={3}
          fill="#f85149" stroke="#0a0e17" strokeWidth={1.5} />
        <text x={padL} y={h - 3} textAnchor="start" className="ax-lbl">{first}</text>
        <text x={w - padR} y={h - 3} textAnchor="end" className="ax-lbl">{last}</text>
      </svg>
    </div>
  );
}
