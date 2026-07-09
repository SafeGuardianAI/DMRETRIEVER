import type { Posture } from "../lib/api";
import { postureColor } from "./TopBar";

// Overall flood-risk gauge — needle + level driven by the worst live Flood Hub
// severity near the event.
export function RiskPanel({ posture }: { posture: Posture }) {
  return (
    <div className="panel">
      <div className="risk-body">
        <div className="risk-top">
          <span className="label">Overall Flood Risk</span>
          <span className="risk-level" style={{ color: postureColor(posture.color) }}>
            {posture.risk}
          </span>
        </div>
        <div className="risk-bar">
          <div className="risk-needle" style={{ left: `${posture.needle}%` }} />
        </div>
        <div className="risk-scale">
          <span>Low</span>
          <span>Moderate</span>
          <span>High</span>
          <span>Severe</span>
        </div>
      </div>
    </div>
  );
}
