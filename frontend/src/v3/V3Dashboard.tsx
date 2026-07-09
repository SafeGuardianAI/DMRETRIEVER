import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  applySelection, EMPTY_SELECTION, parseSelection, selectionToHash, v3api,
  type FeatureCollection, type Report, type ReportsResp, type Selection,
  type Snapshot, type TriageState,
} from "./api";
import { geoBounds, makeProjection, projectLayer, extentPath } from "./geo";
import { V3TopBar } from "./V3TopBar";
import { FlowStrip } from "./FlowStrip";
import { MapPanel, type BoundaryLevel } from "./MapPanel";
import { TriageQueue } from "./TriageQueue";
import { ActivityTabs } from "./ActivityTabs";
import { V3Footer } from "./V3Footer";
import "./v3.css";

const MAP_WIDTH = 1000; // projection space; SVG scales to fit its panel

export default function V3Dashboard() {
  const [reports, setReports] = useState<Report[] | null>(null);
  const [window_, setWindow] = useState<ReportsResp["window"]>({});
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [selection, setSelectionRaw] = useState<Selection>(() =>
    parseSelection(location.hash));
  const [activeId, setActiveId] = useState<string | null>(null);
  const [boundary, setBoundary] = useState<BoundaryLevel>("districts");
  const [coverageMode, setCoverageMode] = useState(false);

  // geo layers — districts always (projection base), others lazy
  const [layers, setLayers] = useState<Partial<Record<BoundaryLevel, FeatureCollection>>>({});
  const [extent, setExtent] = useState<FeatureCollection | null>(null);
  const [extentMissing, setExtentMissing] = useState(false);

  // ── selection is URL-synced (design rule 7) ──────────────────────────────
  const setSelection = useCallback((patch: Partial<Selection>) => {
    setSelectionRaw((prev) => {
      const next = { ...prev, ...patch };
      history.replaceState(null, "", selectionToHash(next));
      return next;
    });
  }, []);

  // ── data loading + 30 s poll (volatile bits only) ────────────────────────
  const loadAll = useCallback(async () => {
    const [rep, snap] = await Promise.all([v3api.reports(), v3api.snapshot()]);
    setReports(rep.reports);
    setWindow(rep.window);
    setSnapshot(snap);
  }, []);

  useEffect(() => {
    loadAll().catch((e) => setError(String(e instanceof Error ? e.message : e)));
    const id = setInterval(() => loadAll().catch(() => {}), 30_000);
    return () => clearInterval(id);
  }, [loadAll]);

  useEffect(() => {
    v3api.geo("districts").then((fc) =>
      setLayers((l) => ({ ...l, districts: fc }))).catch(() => {});
    v3api.geo("extent").then(setExtent).catch(() => setExtentMissing(true));
  }, []);

  useEffect(() => {
    if (boundary !== "districts" && !layers[boundary]) {
      v3api.geo(boundary).then((fc) =>
        setLayers((l) => ({ ...l, [boundary]: fc }))).catch(() => {});
    }
  }, [boundary, layers]);

  // ── projection + projected layers (memoized once per data change) ────────
  const geoBnds = useMemo(
    () => (layers.districts ? geoBounds(layers.districts) : null),
    [layers.districts],
  );

  const projection = useMemo(
    () => (geoBnds ? makeProjection(geoBnds, MAP_WIDTH) : null),
    [geoBnds],
  );

  const projected = useMemo(() => {
    if (!projection) return null;
    const fc = layers[boundary];
    return fc ? projectLayer(fc, projection, boundary) : null;
  }, [projection, layers, boundary]);

  const extentD = useMemo(
    () => (projection && extent ? extentPath(extent, projection) : null),
    [projection, extent],
  );

  // ── triage: optimistic update, then persist (shared decisions file) ──────
  const triage = useCallback((id: string, state: TriageState) => {
    setReports((rs) =>
      rs ? rs.map((r) => (r.id === id ? { ...r, state } : r)) : rs);
    v3api.triage(id, state).catch(() =>
      loadAll().catch(() => {})); // on failure, resync to disk truth
  }, [loadAll]);

  // ── derived views: every panel reads these, not raw reports ──────────────
  const filtered = useMemo(
    () => (reports ? applySelection(reports, selection) : []),
    [reports, selection],
  );
  // KPI base ignores the state filter so chips can count their own states.
  const kpiBase = useMemo(
    () => (reports ? applySelection(reports, selection, ["state"]) : []),
    [reports, selection],
  );
  // Lane counts ignore source/district/state — lanes ARE the source dimension.
  const laneBase = useMemo(
    () => (reports ? applySelection(reports, selection, ["source", "district", "state"]) : []),
    [reports, selection],
  );

  // keep the active card valid under filter changes
  const activeIdRef = useRef(activeId);
  activeIdRef.current = activeId;
  useEffect(() => {
    if (activeIdRef.current && !filtered.some((r) => r.id === activeIdRef.current)) {
      setActiveId(null);
    }
  }, [filtered]);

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

  const loading = !reports || !snapshot;

  return (
    <div id="viewport">
      <div id="stage" className="v3">
        <V3TopBar
          eventState={snapshot?.event_state ?? "steady_state"}
          window={window_}
          selection={selection}
          setSelection={setSelection}
          clearAll={() => {
            setSelectionRaw(EMPTY_SELECTION);
            history.replaceState(null, "", "#/v3");
          }}
        />
        {loading ? (
          <div className="boot"><div className="ring" /><div>Loading incident data…</div></div>
        ) : (
          <div id="page">
            <FlowStrip
              snapshot={snapshot!}
              reports={laneBase}
              selection={selection}
              setSelection={setSelection}
            />
            <div className="dgrid">
              <div className="span-8 col">
                <MapPanel
                  projection={projection}
                  projected={projected}
                  boundary={boundary}
                  setBoundary={setBoundary}
                  extentD={extentD}
                  extentMissing={extentMissing}
                  reports={filtered}
                  kpiBase={kpiBase}
                  allReports={reports!}
                  targets={snapshot!.targets}
                  selection={selection}
                  setSelection={setSelection}
                  activeId={activeId}
                  setActiveId={setActiveId}
                  coverageMode={coverageMode}
                  setCoverageMode={setCoverageMode}
                  geoBnds={geoBnds}
                  window={window_}
                />
              </div>
              <div className="span-4 col">
                <TriageQueue
                  reports={filtered}
                  triage={triage}
                  activeId={activeId}
                  setActiveId={setActiveId}
                  projection={projection}
                  districtPaths={projected}
                  extentD={extentD}
                />
              </div>
            </div>
            <ActivityTabs reports={filtered} setSelection={setSelection} />
            <V3Footer
              snapshot={snapshot!}
              filtered={filtered}
              selection={selection}
            />
          </div>
        )}
      </div>
    </div>
  );
}
