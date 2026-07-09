import { Waves, Clock } from "lucide-react";
import type { FloodEvent, Posture } from "../lib/api";
import { useClock } from "../lib/useClock";

export function postureColor(color: string): string {
  return color === "muted" ? "var(--text-muted)" : `var(--${color})`;
}

export function TopBar({
  posture,
  events,
  selected,
  onSelect,
}: {
  posture: Posture;
  events: FloodEvent[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const { time, date } = useClock();
  const col = postureColor(posture.color);
  return (
    <header id="topbar">
      <div className="brand">
        <div className="hexmark">
          <Waves width={22} height={22} />
        </div>
        <div className="titles">
          <h1>
            BANGLADESH <span className="reg">·</span> FLOOD MANAGEMENT SYSTEM
          </h1>
          <div className="vbar" />
          <div className="status-wrap">
            <span className="label">Status</span>
            <span className="status-text" style={{ color: col }}>
              <span className="blip" />
              <span>{posture.status}</span>
            </span>
          </div>
        </div>
      </div>

      <div className="topbar-right">
        <a className="v3-navlink" href="#/v3" title="Incident monitor (citizen-report triage)">
          Incident monitor →
        </a>
        <div className="evt-pick">
          <span className="label">Event</span>
          <select
            value={selected ?? ""}
            onChange={(e) => onSelect(e.target.value)}
            title="Choose a flood event (data-bearing events only)"
          >
            {events.map((e) => (
              <option key={e.event_id} value={e.event_id}>
                {e.admin} · {e.start?.slice(0, 10)} · {e.area_km2.toFixed(0)}km²
                {dataTag(e)}
              </option>
            ))}
          </select>
        </div>
        <div id="clock">
          <span className="ic">
            <Clock width={22} height={22} />
          </span>
          <div>
            <div className="ctime">{time}</div>
            <div className="cdate">{date}</div>
          </div>
        </div>
      </div>
    </header>
  );
}

function dataTag(e: FloodEvent): string {
  const t: string[] = [];
  if (e.has_hydrology) t.push("HYD");
  if (e.has_weather) t.push("RAIN");
  if (e.has_gdelt) t.push("NEWS");
  if (e.has_sar) t.push("SAR");
  return t.length ? `  [${t.join("/")}]` : "";
}
