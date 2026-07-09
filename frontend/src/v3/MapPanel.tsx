import { useMemo, useState } from "react";
import {
  STATE_COLOR, v3api, type ImageryLayer, type ImageryResp, type Report,
  type Selection,
} from "./api";
import type { Projection, ProjectedFeature } from "./geo";

export type BoundaryLevel = "districts" | "divisions" | "upazilas";

// Imagery layer chips — Sentinel-1 SAR composites, Sentinel-2 true color,
// Dynamic World water change. One static georeferenced PNG at a time.
const IMG_CHIPS: { key: string; label: string; group: "s1" | "s2" | "water" }[] = [
  { key: "s1_before", label: "S1 pre", group: "s1" },
  { key: "s1_after", label: "S1 post", group: "s1" },
  { key: "s2_before", label: "S2 pre", group: "s2" },
  { key: "s2_after", label: "S2 post", group: "s2" },
  { key: "water_change", label: "water Δ", group: "water" },
];

function imgCaption(key: string, l: ImageryLayer): string {
  if (key.startsWith("s1"))
    return `Sentinel-1 VV median · ${l.window?.[0]} → ${l.window?.[1]} · ${l.scenes} scenes`;
  if (key.startsWith("s2"))
    return `Sentinel-2 true color · ${l.date} · ${l.cloud?.toFixed(1) ?? "?"}% cloud`;
  const s = l.stats_ha;
  return `Water change (Dynamic World) · new ${s?.new_water ?? 0} ha · ` +
    `permanent ${s?.permanent ?? 0} ha · receded ${s?.receded ?? 0} ha`;
}

// design doc zone 2 (left): the map is the hub. Hue = verification state
// (pins), lightness = report density (choropleth), SAR extent below, KPI
// chips overlaid — each chip is a filter, not a dead-end gauge.

export function MapPanel({
  projection, projected, boundary, setBoundary, extentD, extentMissing,
  reports, kpiBase, allReports, targets, selection, setSelection,
  activeId, setActiveId, coverageMode, setCoverageMode, geoBnds, window: win,
}: {
  projection: Projection | null;
  projected: ProjectedFeature[] | null;
  boundary: BoundaryLevel;
  setBoundary: (b: BoundaryLevel) => void;
  extentD: string | null;
  extentMissing: boolean;
  reports: Report[]; // fully filtered — pins
  kpiBase: Report[]; // state-filter ignored — KPI chips
  allReports: Report[]; // unfiltered — coverage mode
  targets: { reports: number; with_images: number; verified: number; districts: number };
  selection: Selection;
  setSelection: (p: Partial<Selection>) => void;
  activeId: string | null;
  setActiveId: (id: string | null) => void;
  coverageMode: boolean;
  setCoverageMode: (v: boolean) => void;
  geoBnds: [number, number, number, number] | null;
  window: { start?: string; end?: string };
}) {
  const [imgKey, setImgKey] = useState<string | null>(null);
  const [imgData, setImgData] = useState<Record<string, ImageryResp>>({});
  const [imgLoading, setImgLoading] = useState<string | null>(null);
  const [imgError, setImgError] = useState<string | null>(null);

  const canImagery = !!geoBnds && !!win.start && !!win.end;

  const pickImagery = (key: string | null) => {
    setImgKey(key);
    setImgError(null);
    if (!key || !canImagery) return;
    const group = IMG_CHIPS.find((c) => c.key === key)!.group;
    if (imgData[group]) return; // cached client-side per group
    setImgLoading(group);
    v3api.imagery(geoBnds!, win.start!, win.end!, group)
      .then((resp) => {
        setImgData((d) => ({ ...d, [group]: resp }));
        if (!resp.available) setImgError(resp.reason ?? "Earth Engine unavailable");
        else if (resp.errors && Object.keys(resp.errors).length)
          setImgError(Object.values(resp.errors)[0]);
      })
      .catch((e) => setImgError(String(e instanceof Error ? e.message : e)))
      .finally(() => setImgLoading(null));
  };

  const activeImg: ImageryLayer | null = useMemo(() => {
    if (!imgKey) return null;
    const group = IMG_CHIPS.find((c) => c.key === imgKey)?.group;
    return (group && imgData[group]?.layers?.[imgKey]) || null;
  }, [imgKey, imgData]);
  const densityByDistrict = useMemo(() => {
    const m: Record<string, number> = {};
    for (const r of reports) if (r.district) m[r.district] = (m[r.district] ?? 0) + 1;
    return m;
  }, [reports]);

  const coveredDistricts = useMemo(() => {
    const s = new Set<string>();
    for (const r of allReports) if (r.district) s.add(r.district);
    return s;
  }, [allReports]);

  const maxDensity = Math.max(1, ...Object.values(densityByDistrict));

  const kpis = useMemo(() => {
    const districts = new Set<string>();
    let images = 0, verified = 0;
    for (const r of kpiBase) {
      if (r.district) districts.add(r.district);
      if (r.media_url) images++;
      if (r.state === "verified") verified++;
    }
    return { total: kpiBase.length, images, verified, districts: districts.size };
  }, [kpiBase]);

  const pins = useMemo(
    () => reports.filter((r) => r.lat != null && r.lon != null),
    [reports],
  );

  return (
    <div className="panel v3-map-panel">
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">Bangladesh map</span>
          <span className="panel-sub">
            pins = reports (hue = triage state) · blue = SAR flood extent ·
            click a polygon to filter
          </span>
        </div>
        <div className="v3-boundary">
          {(["divisions", "districts", "upazilas"] as BoundaryLevel[]).map((b) => (
            <button key={b}
              className={`v3-chip ${boundary === b ? "on" : ""}`}
              onClick={() => setBoundary(b)}>
              {b}
            </button>
          ))}
        </div>
      </div>

      <div className="v3-map-body">
        {/* KPI chips — components.kpi_card, as filters (design rule 3) */}
        <div className="v3-kpis">
          <KpiChip label="Reports" value={kpis.total} target={targets.reports}
            active={false} onClick={() => setSelection({ state: null })} />
          <KpiChip label="With pictures" value={kpis.images} target={targets.with_images} />
          <KpiChip label="Verified" value={kpis.verified} target={targets.verified}
            color="var(--success)"
            active={selection.state === "verified"}
            onClick={() =>
              setSelection({ state: selection.state === "verified" ? null : "verified" })} />
          <KpiChip label="Districts" value={kpis.districts} target={targets.districts}
            active={coverageMode}
            onClick={() => setCoverageMode(!coverageMode)}
            hint={coverageMode ? "showing gaps" : "show gaps"} />
        </div>

        {/* imagery chips — one georeferenced scene at a time, under the pins */}
        <div className="v3-imgchips">
          <span className="v3-imgchips-label">🛰</span>
          <button className={`v3-chip ${imgKey == null ? "on" : ""}`}
            onClick={() => pickImagery(null)}>none</button>
          {IMG_CHIPS.map((c) => (
            <button key={c.key}
              className={`v3-chip ${imgKey === c.key ? "on" : ""}`}
              disabled={!canImagery}
              title={canImagery
                ? "Fetch from Earth Engine (first load takes a moment)"
                : "Needs a batch window — run the pipeline first"}
              onClick={() => pickImagery(c.key)}>
              {c.label}
            </button>
          ))}
          {imgLoading && <span className="v3-imgstatus">querying Earth Engine…</span>}
          {imgError && !imgLoading && (
            <span className="v3-imgstatus err">{imgError}</span>
          )}
          {imgKey && !imgLoading && !activeImg && !imgError && imgData[IMG_CHIPS.find((c) => c.key === imgKey)!.group] && (
            <span className="v3-imgstatus">no scene for this layer/window</span>
          )}
        </div>

        {!projection || !projected ? (
          <div className="empty">Loading boundaries… (needs data/bd-*.geojson —
            generate with <code>python scripts/build_admin_geojson.py</code>)</div>
        ) : (
          <svg
            className="v3-svgmap"
            viewBox={`0 0 ${projection.width} ${projection.height}`}
            preserveAspectRatio="xMidYMid meet"
          >
            {/* admin polygons: lightness = density; amber = coverage gap */}
            {projected.map((f, i) => {
              const n = f.district ? densityByDistrict[f.district] ?? 0 : 0;
              const gap = coverageMode && f.district && !coveredDistricts.has(f.district);
              const isSel = f.district != null && f.district === selection.district;
              const fill = gap
                ? "rgba(210,153,34,0.28)"
                : n > 0
                  ? `rgba(88,166,255,${0.10 + 0.45 * (n / maxDensity)})`
                  : "rgba(88,166,255,0.05)";
              return (
                <path
                  key={`${boundary}-${i}`}
                  d={f.path}
                  className={`v3-poly ${f.district ? "clickable" : ""} ${isSel ? "selected" : ""}`}
                  fill={fill}
                  onClick={() =>
                    f.district &&
                    setSelection({ district: isSel ? null : f.district })}
                >
                  <title>
                    {f.name}{f.bnName ? ` · ${f.bnName}` : ""}
                    {f.district ? ` — ${densityByDistrict[f.district] ?? 0} reports` : ""}
                  </title>
                </path>
              );
            })}

            {/* satellite imagery overlay — georeferenced to the request bbox.
                preserveAspectRatio="none" is correct: EE thumbs use the
                region's degree aspect; this projection is linear in lon/lat. */}
            {activeImg && geoBnds && (
              <image
                href={activeImg.url}
                x={projection.x(geoBnds[0])}
                y={projection.y(geoBnds[3])}
                width={projection.x(geoBnds[2]) - projection.x(geoBnds[0])}
                height={projection.y(geoBnds[1]) - projection.y(geoBnds[3])}
                preserveAspectRatio="none"
                opacity={0.85}
                pointerEvents="none"
              />
            )}

            {/* SAR flood extent */}
            {extentD && (
              <path d={extentD} className="v3-extent" fillRule="evenodd" />
            )}

            {/* report pins — hue = state, the page's one pre-attentive code */}
            {pins.map((r) => {
              const active = r.id === activeId;
              return (
                <circle
                  key={r.id}
                  cx={projection.x(r.lon!)}
                  cy={projection.y(r.lat!)}
                  r={active ? 9 : 5.5}
                  className={`v3-pin ${active ? "active" : ""}`}
                  fill={STATE_COLOR[r.state]}
                  onClick={() => setActiveId(active ? null : r.id)}
                >
                  <title>
                    {r.source} · {r.district ?? "?"} · {r.state}
                    {"\n"}{r.title.slice(0, 110)}
                  </title>
                </circle>
              );
            })}
          </svg>
        )}

        <div className="v3-map-foot">
          {imgKey && activeImg && (
            <span className="v3-imgcaption">{imgCaption(imgKey, activeImg)}</span>
          )}
          {extentMissing && (
            <span className="v3-missing">
              SAR extent unavailable — run the Stage-1 pipeline to generate
              flood_extent.geojson
            </span>
          )}
          <span>
            {pins.length}/{reports.length} reports placed
            {reports.length - pins.length > 0
              ? ` · ${reports.length - pins.length} without a recognizable place`
              : ""}
          </span>
        </div>
      </div>
    </div>
  );
}

function KpiChip({
  label, value, target, color, active, onClick, hint,
}: {
  label: string;
  value: number;
  target: number;
  color?: string;
  active?: boolean;
  onClick?: () => void;
  hint?: string;
}) {
  const pct = Math.min(100, Math.round((100 * value) / target));
  const Tag = onClick ? "button" : "div";
  return (
    <Tag className={`v3-kpi ${onClick ? "clickable" : ""} ${active ? "active" : ""}`}
      onClick={onClick} title={hint}>
      <span className="v3-kpi-l">{label}</span>
      <span className="v3-kpi-v mono" style={color ? { color } : undefined}>
        {value}<span className="v3-kpi-t">/{target}</span>
      </span>
      <span className="v3-kpi-bar">
        <span style={{ width: `${pct}%`, background: color ?? "var(--accent)" }} />
      </span>
    </Tag>
  );
}
