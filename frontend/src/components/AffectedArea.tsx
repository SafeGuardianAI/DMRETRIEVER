import { Waves, TrendingUp, Users } from "lucide-react";
import type { Overview } from "../lib/api";

// Affected area = the event polygon area (km²); the trend line shows the
// SAR-detected inundation extent or exposed population when present.
export function AffectedArea({ ov }: { ov: Overview }) {
  const hasFlood = ov.flood_area_km2 != null;
  const hasPop = ov.exposed_pop != null;
  return (
    <div className="panel" style={{ flex: "0 0 auto" }}>
      <div className="aa">
        <div>
          <div className="label" style={{ marginBottom: 6 }}>Affected Area</div>
          <div className="v">
            {ov.area_km2.toFixed(0)}
            <span className="u">km²</span>
          </div>
        </div>
        <div className="trend">
          <div className="ic-box">
            <Waves width={20} height={20} />
          </div>
          {hasFlood ? (
            <div className="delta">
              <TrendingUp width={13} height={13} />
              <span>{ov.flood_area_km2}km² SAR</span>
            </div>
          ) : hasPop ? (
            <div className="delta" style={{ color: "var(--text-secondary)" }}>
              <Users width={13} height={13} />
              <span>{ov.exposed_pop!.toLocaleString()}</span>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
