import { useCallback, useEffect, useRef, useState } from "react";
import {
  api, type Alert, type FloodEvent, type GaugesResp, type Hydrology,
  type Overview, type TableResp, type Weather,
} from "./lib/api";
import { Stage } from "./components/Stage";
import { TopBar, postureColor } from "./components/TopBar";
import { SummaryStrip } from "./components/SummaryStrip";
import { FloodMapPanel } from "./components/FloodMapPanel";
import { RiskPanel } from "./components/RiskPanel";
import { RiverChart } from "./components/RiverChart";
import { RainChart } from "./components/RainChart";
import { AffectedArea } from "./components/AffectedArea";
import { GaugeStatusDonut } from "./components/GaugeStatusDonut";
import { AlertsPanel } from "./components/AlertsPanel";
import { DataTable } from "./components/DataTable";
import { Tweaks } from "./components/Tweaks";

const emptyTable = (name: string): TableResp => ({ name, columns: [], lead: [], rows: [], count: 0 });

interface Bundle {
  overview: Overview;
  hydrology: Hydrology;
  weather: Weather;
  gauges: GaugesResp;
  alerts: Alert[];
  gdelt: TableResp;
  youtube: TableResp;
  osm: TableResp;
  runs: TableResp;
}

export default function App() {
  const [events, setEvents] = useState<FloodEvent[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [data, setData] = useState<Bundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [density, setDensity] = useState("regular");
  const [accent, setAccent] = useState({ a: "#58a6ff", b: "#79c0ff" });

  useEffect(() => {
    const st = document.getElementById("stage");
    if (st) {
      st.style.setProperty("--accent", accent.a);
      st.style.setProperty("--accent-bright", accent.b);
    }
  }, [accent, data]);

  useEffect(() => {
    (async () => {
      try {
        const h = await api.health();
        if (!h.gpkg_exists) throw new Error("GeoPackage not found by the API. Set DASHBOARD_GPKG.");
        const { events } = await api.events();
        if (!events.length) throw new Error("No data-bearing flood events found in the GeoPackage.");
        setEvents(events);
        setSelected(events[0].event_id);
      } catch (e) {
        setError(String(e instanceof Error ? e.message : e));
      }
    })();
  }, []);

  const load = useCallback(async (id: string) => {
    const [overview, hydrology, weather, gauges, alertsResp] = await Promise.all([
      api.overview(id), api.hydrology(id), api.weather(id), api.gauges(id), api.alerts(id),
    ]);
    const [gdelt, youtube, osm, runs] = await Promise.all([
      api.table("gdelt", id).catch(() => emptyTable("gdelt")),
      api.table("youtube", id).catch(() => emptyTable("youtube")),
      api.table("osm", id).catch(() => emptyTable("osm")),
      api.table("runs", id).catch(() => emptyTable("runs")),
    ]);
    setData({ overview, hydrology, weather, gauges, alerts: alertsResp.alerts, gdelt, youtube, osm, runs });
  }, []);

  useEffect(() => {
    if (!selected) return;
    setData(null);
    load(selected).catch((e) => setError(String(e instanceof Error ? e.message : e)));
  }, [selected, load]);

  // ---- per-event skill runs (the "run the `doc` skill" buttons) -----------
  // skill -> table-endpoint name; matches api/skills.py RUNNABLE.
  const SKILL_TABLE: Record<string, string> = { doc: "gdelt", youtube: "youtube", osm: "osm" };
  const [skillBusy, setSkillBusy] = useState<Record<string, boolean>>({});
  const [skillErr, setSkillErr] = useState<Record<string, string | null>>({});
  const selectedRef = useRef(selected);
  selectedRef.current = selected;

  // a different event was picked — stale run feedback shouldn't carry over
  useEffect(() => { setSkillErr({}); }, [selected]);

  const runSkill = useCallback(async (skill: string) => {
    const eventId = selectedRef.current;
    if (!eventId) return;
    setSkillBusy((b) => ({ ...b, [skill]: true }));
    setSkillErr((e) => ({ ...e, [skill]: null }));
    try {
      await api.runSkill(skill, eventId);
      // poll until the job leaves "running" (skill runs take 10 s – minutes)
      for (;;) {
        await new Promise((r) => setTimeout(r, 4000));
        const { jobs } = await api.skillJobs(eventId);
        const job = jobs.find((j) => j.skill === skill);
        if (!job || job.state === "running") continue;
        if (job.state === "error") {
          setSkillErr((e) => ({ ...e, [skill]: job.error ?? "skill failed" }));
        }
        break;
      }
    } catch (e) {
      setSkillErr((er) => ({ ...er, [skill]: String(e instanceof Error ? e.message : e) }));
    } finally {
      setSkillBusy((b) => ({ ...b, [skill]: false }));
    }
    // refresh the affected table + run history — unless the user moved on
    if (selectedRef.current !== eventId) return;
    const name = SKILL_TABLE[skill];
    const [tbl, runs] = await Promise.all([
      api.table(name, eventId).catch(() => emptyTable(name)),
      api.table("runs", eventId).catch(() => emptyTable("runs")),
    ]);
    setData((d) => (d ? { ...d, [name]: tbl, runs } : d));
  }, []);

  const skillAction = (skill: string, label: string) => ({
    label,
    onClick: () => runSkill(skill),
    busy: !!skillBusy[skill],
    error: skillErr[skill],
  });

  // "live" refresh of the volatile bits (gauges + alerts)
  useEffect(() => {
    if (!selected) return;
    const id = setInterval(async () => {
      try {
        const [gauges, alertsResp] = await Promise.all([api.gauges(selected), api.alerts(selected)]);
        setData((d) => (d ? { ...d, gauges, alerts: alertsResp.alerts } : d));
      } catch { /* keep last good */ }
    }, 30000);
    return () => clearInterval(id);
  }, [selected]);

  if (error) {
    return (
      <div className="boot err">
        <div>⚠ {error}</div>
        <div style={{ color: "var(--text-muted)", fontSize: 12 }}>
          Start the API: <code>uv run uvicorn api.main:app --port 8000</code>
        </div>
      </div>
    );
  }

  const posture = data?.overview.posture ?? { risk: "—", needle: 8, color: "muted", status: "Loading…" };

  return (
    <Stage density={density}>
      <TopBar posture={posture} events={events} selected={selected} onSelect={setSelected} />

      {!data ? (
        <div className="boot"><div className="ring" /><div>Loading event data…</div></div>
      ) : (
        <div id="page">
          <SummaryStrip ov={data.overview} />

          {/* map + risk rail */}
          <div className="dgrid">
            <div className="span-8">
              <FloodMapPanel gauges={data.gauges} />
            </div>
            <div className="span-4 col">
              <RiskPanel posture={data.overview.posture} />
              <AffectedArea ov={data.overview} />
              <GaugeStatusDonut ov={data.overview} />
            </div>
          </div>

          {/* hydrometeorology */}
          <div className="section-h">Hydrometeorology</div>
          <div className="dgrid">
            <div className="span-6">
              <div className="panel">
                <div className="panel-head">
                  <div className="h-l">
                    <span className="panel-title">River Levels</span>
                    <span className="panel-sub">Open-Meteo GloFAS · {data.hydrology.unit}</span>
                  </div>
                  <span className="panel-act mono" style={{ color: riverColor(data.hydrology, posture.color) }}>
                    {data.hydrology.now != null ? `${data.hydrology.now} ${data.hydrology.unit}` : "—"}
                  </span>
                </div>
                <div className="panel-body" style={{ paddingTop: 8 }}>
                  <RiverChart data={data.hydrology} />
                </div>
              </div>
            </div>
            <div className="span-6">
              <div className="panel">
                <div className="panel-head">
                  <div className="h-l">
                    <span className="panel-title">Rainfall &amp; ET</span>
                    <span className="panel-sub">Open-Meteo ERA5 · mm/day · ET line (purple)</span>
                  </div>
                  <span className="panel-act mono" style={{ color: "var(--cyan)" }}>
                    {data.weather.total}mm
                  </span>
                </div>
                <div className="panel-body" style={{ paddingTop: 8 }}>
                  <RainChart data={data.weather} />
                </div>
              </div>
            </div>
          </div>

          {/* signals + sources */}
          <div className="section-h">Signals &amp; Sources</div>
          <div className="dgrid">
            <div className="span-8">
              <DataTable title="GDELT Articles" subtitle="News matched to the event window, DMRetriever-ranked"
                resp={data.gdelt} emptyHint="No GDELT articles for this event yet."
                action={skillAction("doc", "Run doc skill")} />
            </div>
            <div className="span-4">
              <AlertsPanel alerts={data.alerts} />
            </div>
          </div>
          <div className="dgrid">
            <div className="span-6">
              <DataTable title="YouTube" subtitle="Flood videos for the event window"
                resp={data.youtube} emptyHint="No YouTube rows for this event yet."
                action={skillAction("youtube", "Run youtube skill")} />
            </div>
            <div className="span-6">
              <DataTable title="OSM Landmarks" subtitle="Geolocation anchors inside the event bbox"
                resp={data.osm} emptyHint="No OSM rows for this event yet."
                action={skillAction("osm", "Run osm skill")} />
            </div>
          </div>

          {/* run history */}
          <div className="section-h">Run History</div>
          <DataTable title="Pipeline Runs" subtitle="floods_run_meta · most recent first" resp={data.runs} />
        </div>
      )}

      <Tweaks density={density} setDensity={setDensity} accent={accent.a} setAccent={setAccent} />
    </Stage>
  );
}

function riverColor(h: Hydrology, postureCol: string): string {
  if (h.now != null && h.alarm != null && h.now >= h.alarm) return "var(--danger)";
  return postureColor(postureCol);
}
