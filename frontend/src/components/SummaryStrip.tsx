import type { Overview } from "../lib/api";
import { postureColor } from "./TopBar";

// Event summary metric cards (mirrors the Streamlit st.metric row at the top of
// the main area).
export function SummaryStrip({ ov }: { ov: Overview }) {
  const ev = ov.event;
  const win = ev ? `${ev.start?.slice(0, 10) || "?"} → ${ev.end?.slice(0, 10) || "?"}` : "—";
  const cards: { k: string; v: string; cls?: string; color?: string }[] = [
    { k: "Event ID", v: ev?.event_id ?? "—" },
    { k: "Admin", v: ev?.admin ?? "—", cls: "sm" },
    { k: "Window", v: win, cls: "sm" },
    { k: "Area", v: ev ? `${ov.area_km2.toFixed(0)} km²` : "—" },
    {
      k: "Flooding gauges",
      v: `${ov.flooding_gauges} / ${ov.gauge_total}`,
      color: ov.flooding_gauges > 0 ? "var(--danger)" : "var(--success)",
    },
    { k: "Risk", v: ov.posture.risk, color: postureColor(ov.posture.color) },
  ];
  return (
    <div className="dgrid">
      {cards.map((c) => (
        <div className="metric span-2" key={c.k}>
          <span className="mk">{c.k}</span>
          <span className={"mv " + (c.cls ?? "")} style={c.color ? { color: c.color } : undefined}>
            {c.v}
          </span>
        </div>
      ))}
    </div>
  );
}
