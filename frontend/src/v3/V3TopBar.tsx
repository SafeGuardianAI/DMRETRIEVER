import { Waves, Clock, X } from "lucide-react";
import { useClock } from "../lib/useClock";
import { STATE_LABEL, type Selection } from "./api";

// design doc zone 0: the ≤4-chunk answer — event state, window, filters, clock.

const EVENT_STATES: Record<string, { label: string; color: string }> = {
  steady_state: { label: "Steady state", color: "var(--text-muted)" },
  watching: { label: "Watching — signal density rising", color: "var(--warning)" },
  active_event: { label: "Active event", color: "var(--danger)" },
  post_event: { label: "Post-event recovery", color: "var(--accent)" },
};

const WINDOWS: { label: string; days: number | null }[] = [
  { label: "All data", days: null },
  { label: "7 days", days: 7 },
  { label: "30 days", days: 30 },
  { label: "90 days", days: 90 },
  { label: "1 year", days: 365 },
];

export function V3TopBar({
  eventState, window, selection, setSelection, clearAll,
}: {
  eventState: string;
  window: { start?: string; end?: string };
  selection: Selection;
  setSelection: (p: Partial<Selection>) => void;
  clearAll: () => void;
}) {
  const { time, date } = useClock();
  const st = EVENT_STATES[eventState] ?? EVENT_STATES.steady_state;
  const chips: { label: string; clear: Partial<Selection> }[] = [];
  if (selection.district) chips.push({ label: selection.district, clear: { district: null } });
  if (selection.source) chips.push({ label: selection.source, clear: { source: null } });
  if (selection.state) chips.push({ label: STATE_LABEL[selection.state], clear: { state: null } });

  return (
    <header id="topbar">
      <div className="brand">
        <div className="hexmark"><Waves width={22} height={22} /></div>
        <div className="titles">
          <h1>BANGLADESH <span className="reg">·</span> FLOOD INCIDENT MONITOR</h1>
          <div className="vbar" />
          <div className="status-wrap">
            <span className="label">Event</span>
            <span className="status-text" style={{ color: st.color }}>
              <span className="blip" />
              <span>{st.label}</span>
            </span>
          </div>
        </div>
      </div>

      <div className="topbar-right">
        {/* active filters travel with the operator — never memorized */}
        {chips.length > 0 && (
          <div className="v3-filterchips">
            {chips.map((c) => (
              <button key={c.label} className="v3-chip on"
                onClick={() => setSelection(c.clear)} title="Clear this filter">
                {c.label} <X width={10} height={10} />
              </button>
            ))}
            <button className="v3-chip" onClick={clearAll}>clear all</button>
          </div>
        )}
        <div className="evt-pick">
          <span className="label">Window {window.start ? `· batch ${window.start} → ${window.end}` : ""}</span>
          <select
            value={selection.days == null ? "" : String(selection.days)}
            onChange={(e) =>
              setSelection({ days: e.target.value ? Number(e.target.value) : null })}
          >
            {WINDOWS.map((w) => (
              <option key={w.label} value={w.days == null ? "" : String(w.days)}>
                {w.label}
              </option>
            ))}
          </select>
        </div>
        <a className="v3-navlink" href="#/" title="Event control room (GeoPackage view)">
          ← Control room
        </a>
        <div id="clock">
          <span className="ic"><Clock width={22} height={22} /></span>
          <div>
            <div className="ctime">{time}</div>
            <div className="cdate">{date}</div>
          </div>
        </div>
      </div>
    </header>
  );
}
