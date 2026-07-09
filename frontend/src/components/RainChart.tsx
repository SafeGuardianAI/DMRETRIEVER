import { useSize } from "../lib/useSize";
import type { Weather } from "../lib/api";

// Reference-ET overlay (mm/day) drawn on its own scale so it reads against the
// rainfall bars without dominating them.
function etLine(
  et: number[], n: number, h: number,
  padT: number, padB: number, gap: number, bw: number,
) {
  if (!et || et.length < 2 || Math.max(...et) <= 0) return null;
  const max = Math.max(...et) * 1.25;
  const cx = (i: number) => i * (bw + gap) + bw / 2;
  const cy = (v: number) => padT + (1 - v / max) * (h - padT - padB);
  let d = `M ${cx(0)} ${cy(et[0])}`;
  for (let i = 1; i < Math.min(n, et.length); i++) d += ` L ${cx(i)} ${cy(et[i])}`;
  return <path d={d} fill="none" stroke="var(--purple)" strokeWidth={1.4} strokeOpacity={0.85} />;
}

// Rainfall bar chart (ported from charts.js rainChart) — real precipitation.
export function RainChart({ data }: { data: Weather }) {
  const { ref, w, h } = useSize<HTMLDivElement>();
  const vals = data.precipitation;
  if (!vals.length) {
    return <div className="empty">No precipitation data for this event.</div>;
  }
  const padB = 14, padT = 6;
  const max = Math.max(...vals, 0.001) * 1.1;
  const n = vals.length, gap = 2;
  const bw = (w - gap * (n - 1)) / n;
  const lines = [0.5, 1];
  const first = data.dates[0]?.slice(5) ?? "";
  const last = data.dates[data.dates.length - 1]?.slice(5) ?? "";

  return (
    <div className="chart-host" ref={ref} style={{ height: 96 }}>
      <svg viewBox={`0 0 ${w} ${h}`} width="100%" height="100%" preserveAspectRatio="none">
        {lines.map((f, i) => (
          <line key={i} x1={0} y1={padT + (1 - f) * (h - padT - padB)} x2={w}
            y2={padT + (1 - f) * (h - padT - padB)} stroke="#21283b" strokeWidth={0.8} />
        ))}
        {vals.map((v, i) => {
          const bh = Math.max(2, (v / max) * (h - padT - padB));
          const x = i * (bw + gap);
          const y = h - padB - bh;
          const peak = v > max * 0.72;
          return (
            <rect key={i} x={x} y={y} width={bw} height={bh} rx={1.2}
              fill={peak ? "#39d2c0" : "rgba(57,210,192,.45)"} />
          );
        })}
        {/* reference ET (et0) line on its own scale — purple */}
        {etLine(data.et0, vals.length, h, padT, padB, gap, bw)}
        <text x={0} y={h - 2} textAnchor="start" className="ax-lbl">{first}</text>
        <text x={w} y={h - 2} textAnchor="end" className="ax-lbl">{last}</text>
      </svg>
    </div>
  );
}
