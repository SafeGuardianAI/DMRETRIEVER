import { Waves, FileText, TriangleAlert, Gauge, Bell, type LucideIcon } from "lucide-react";
import type { Alert } from "../lib/api";

const ICONS: Record<string, LucideIcon> = {
  waves: Waves,
  "file-text": FileText,
  "triangle-alert": TriangleAlert,
  gauge: Gauge,
};
const SEV_LABEL: Record<Alert["sev"], string> = { crit: "Alert", warn: "Warning", info: "Log" };

export function AlertsPanel({ alerts }: { alerts: Alert[] }) {
  return (
    <div className="panel" id="alertsPanel">
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">Recent Alerts</span>
        </div>
        <span className="panel-act">
          <span style={{ width: 6, height: 6, borderRadius: "50%", background: "var(--cyan)", display: "inline-block" }} />
          Live
        </span>
      </div>
      <div id="alerts">
        {alerts.length === 0 && (
          <div className="empty">No active alerts for this event.</div>
        )}
        {alerts.map((a, i) => {
          const Ic = ICONS[a.ic] || Bell;
          return (
            <div className={`alert ${a.sev}`} key={`${a.title}-${i}`}>
              <div className="ab">
                <Ic width={14} height={14} />
              </div>
              <div className="am">
                <div className="at">
                  <b className="sev">{SEV_LABEL[a.sev]}:</b> {a.title}
                </div>
                <div className="meta">{a.meta}</div>
              </div>
              <div className="tm">{a.time}</div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
