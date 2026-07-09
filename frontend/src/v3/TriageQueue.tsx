import { useEffect, useMemo, useRef, useState } from "react";
import { ExternalLink, MapPin, Satellite } from "lucide-react";
import {
  STATE_COLOR, STATE_LABEL, v3api, type GeolocateResp, type ImageryResp,
  type Report, type TriageState,
} from "./api";
import type { Projection, ProjectedFeature } from "./geo";

// design doc zone 2 (right): proximity-compatibility — everything one
// judgment needs lives in one card: snippet, source, age, mini-map over the
// SAR extent, computed inside/outside flag, Y/N/M actions. Keyboard-first
// (Y/N/M decide, J/K move) so triage is a sustained-attention flow.

const QUEUE_LIMIT = 60;

export function TriageQueue({
  reports, triage, activeId, setActiveId, projection, districtPaths, extentD,
}: {
  reports: Report[];
  triage: (id: string, state: TriageState) => void;
  activeId: string | null;
  setActiveId: (id: string | null) => void;
  projection: Projection | null;
  districtPaths: ProjectedFeature[] | null;
  extentD: string | null;
}) {
  // pending first (newest first), then decided — the queue is a worklist
  const queue = useMemo(() => {
    const pending = reports.filter((r) => r.state === "pending");
    const decided = reports.filter((r) => r.state !== "pending");
    return [...pending, ...decided].slice(0, QUEUE_LIMIT);
  }, [reports]);

  const pendingCount = useMemo(
    () => reports.filter((r) => r.state === "pending").length,
    [reports],
  );

  const listRef = useRef<HTMLDivElement>(null);

  // keyboard: J/K navigate, Y/N/M decide, U undo — global, but never while typing
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT") return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if (!["j", "k", "y", "n", "m", "u"].includes(k)) return;
      e.preventDefault();
      const idx = queue.findIndex((r) => r.id === activeId);
      if (k === "j" || k === "k") {
        const next = idx < 0 ? 0 : Math.min(queue.length - 1, Math.max(0, idx + (k === "j" ? 1 : -1)));
        if (queue[next]) setActiveId(queue[next].id);
        return;
      }
      const r = idx >= 0 ? queue[idx] : null;
      if (!r) return;
      if (k === "y") triage(r.id, "verified");
      else if (k === "n") triage(r.id, "rejected");
      else if (k === "m") triage(r.id, "need_more");
      else if (k === "u") triage(r.id, "pending");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [queue, activeId, setActiveId, triage]);

  // keep the active card visible (map-pin click scrolls the queue)
  useEffect(() => {
    if (!activeId || !listRef.current) return;
    listRef.current
      .querySelector(`[data-rid="${CSS.escape(activeId)}"]`)
      ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [activeId]);

  return (
    <div className="panel v3-queue-panel">
      <div className="panel-head">
        <div className="h-l">
          <span className="panel-title">Triage queue</span>
          <span className="panel-sub">
            <kbd>J</kbd>/<kbd>K</kbd> move · <kbd>Y</kbd> confirm ·{" "}
            <kbd>N</kbd> reject · <kbd>M</kbd> need more · <kbd>U</kbd> undo
          </span>
        </div>
        <span className="panel-act mono" style={{ color: "var(--warning)" }}>
          {pendingCount} pending
        </span>
      </div>
      <div className="v3-queue" ref={listRef}>
        {queue.length === 0 ? (
          <div className="empty">
            Nothing matches the current filters. Run the pipeline
            (<code>python scripts/app_v3.py --social-only</code>) to ingest reports.
          </div>
        ) : (
          queue.map((r) => (
            <TriageCard
              key={r.id}
              r={r}
              active={r.id === activeId}
              onSelect={() => setActiveId(r.id === activeId ? null : r.id)}
              triage={triage}
              projection={projection}
              districtPaths={districtPaths}
              extentD={extentD}
            />
          ))
        )}
        {reports.length > QUEUE_LIMIT && (
          <div className="empty">
            showing {QUEUE_LIMIT} of {reports.length} — narrow the filters
          </div>
        )}
      </div>
    </div>
  );
}

function TriageCard({
  r, active, onSelect, triage, projection, districtPaths, extentD,
}: {
  r: Report;
  active: boolean;
  onSelect: () => void;
  triage: (id: string, state: TriageState) => void;
  projection: Projection | null;
  districtPaths: ProjectedFeature[] | null;
  extentD: string | null;
}) {
  const sarChip =
    r.sar === "inside"
      ? { txt: "⚑ inside SAR extent", cls: "in" }
      : r.sar === "outside"
        ? { txt: "⚑ outside SAR extent", cls: "out" }
        : r.sar === "no_extent"
          ? { txt: "no SAR data", cls: "na" }
          : { txt: "no location", cls: "na" };

  return (
    <div
      data-rid={r.id}
      className={`v3-card ${active ? "active" : ""}`}
      style={{ borderLeftColor: STATE_COLOR[r.state] }}
      onClick={onSelect}
    >
      <div className="v3-card-top">
        <span className="v3-src mono">{r.source}</span>
        <span className="v3-when">{r.date ? r.date.slice(0, 16).replace("T", " ") : "—"}</span>
        <span className="v3-dist">
          {r.district ?? "—"}
          {r.placement === "district" ? " ≈" : ""}
        </span>
        <span className="v3-state" style={{ color: STATE_COLOR[r.state] }}>
          {STATE_LABEL[r.state]}
        </span>
      </div>

      <div className="v3-card-mid">
        <div className="v3-card-text">
          <div className="v3-title">{r.title || "(untitled)"}</div>
          {r.snippet && <div className="v3-snippet">{r.snippet.slice(0, 200)}</div>}
          {r.media_url && (
            <img className="v3-media" src={r.media_url} alt="" loading="lazy" />
          )}
          <span className={`v3-sar ${sarChip.cls}`}>{sarChip.txt}</span>
        </div>
        {/* proximity-compatibility: the location-vs-extent comparison, in-card */}
        {projection && r.lat != null && r.lon != null && (
          <MiniMap
            projection={projection}
            districtPaths={districtPaths}
            extentD={extentD}
            lat={r.lat}
            lon={r.lon}
            color={STATE_COLOR[r.state]}
          />
        )}
      </div>

      <CardImagery r={r} />
      <CardGeolocate r={r} />

      <div className="v3-card-actions" onClick={(e) => e.stopPropagation()}>
        {r.state === "pending" ? (
          <>
            <button className="v3-act yes" onClick={() => triage(r.id, "verified")}>
              ✓ Confirm
            </button>
            <button className="v3-act no" onClick={() => triage(r.id, "rejected")}>
              ✗ Reject
            </button>
            <button className="v3-act more" onClick={() => triage(r.id, "need_more")}>
              ? Need more
            </button>
          </>
        ) : (
          <button className="v3-act" onClick={() => triage(r.id, "pending")}>
            ↩ Undo
          </button>
        )}
        {r.url && (
          <a className="v3-act link" href={r.url} target="_blank" rel="noreferrer">
            <ExternalLink width={11} height={11} /> Source
          </a>
        )}
      </div>
    </div>
  );
}

// Per-card before/after satellite strip — the evidence behind the SAR flag.
// Lazy: nothing is fetched until the operator asks (GEE thumbs take seconds).
const CARD_IMG_LABELS: Record<string, string> = {
  s1_before: "S1 pre", s1_after: "S1 post",
  s2_before: "S2 pre", s2_after: "S2 post",
};

function CardImagery({ r }: { r: Report }) {
  const [open, setOpen] = useState(false);
  const [resp, setResp] = useState<ImageryResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (r.lat == null || r.lon == null || !r.date) return null;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (!next || resp || loading) return;
    const d = r.date!.slice(0, 10);
    setLoading(true);
    v3api.imagery(
      [r.lon! - 0.18, r.lat! - 0.14, r.lon! + 0.18, r.lat! + 0.14],
      d, d, "s1,s2",
    )
      .then((x) => {
        setResp(x);
        if (!x.available) setError(x.reason ?? "Earth Engine unavailable");
      })
      .catch((e) => setError(String(e instanceof Error ? e.message : e)))
      .finally(() => setLoading(false));
  };

  const thumbs = Object.entries(resp?.layers ?? {})
    .filter(([, v]) => v?.url) as [string, NonNullable<ImageryResp["layers"]>[string]][];

  return (
    <div onClick={(e) => e.stopPropagation()}>
      <button className="v3-act" onClick={toggle}>
        <Satellite width={11} height={11} /> {open ? "Hide imagery" : "Imagery"}
      </button>
      {open && (
        <div className="v3-cardimg">
          {loading && <span className="v3-imgstatus">querying Earth Engine…</span>}
          {error && <span className="v3-imgstatus err">{error}</span>}
          {!loading && !error && resp && thumbs.length === 0 && (
            <span className="v3-imgstatus">no scenes near this date</span>
          )}
          {!loading && thumbs.length > 0 && (
            <div className="v3-cardimg-grid">
              {thumbs.map(([k, v]) => (
                <figure key={k}>
                  <img src={v!.url} alt={k} loading="lazy" />
                  <figcaption>
                    {CARD_IMG_LABELS[k] ?? k}
                    {v!.date ? ` · ${v!.date}` : v!.window ? ` · ${v!.window[0]}→${v!.window[1]}` : ""}
                    {v!.cloud != null ? ` · ${v!.cloud.toFixed(0)}% cloud` : ""}
                  </figcaption>
                </figure>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// Per-card VLM geolocation — Claude extracts OSM-style features + signage
// from the report image; the API ranks cached Overpass landmarks against
// them. Output is evidence for the analyst, not an autonomous placement.
function CardGeolocate({ r }: { r: Report }) {
  const [open, setOpen] = useState(false);
  const [resp, setResp] = useState<GeolocateResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!r.media_url || r.lat == null || r.lon == null) return null;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (!next || resp || loading) return;
    setLoading(true);
    v3api.geolocate(r.media_url!, r.lat!, r.lon!)
      .then((x) => {
        setResp(x);
        if (!x.available) setError(x.reason ?? "geolocation unavailable");
      })
      .catch((e) => setError(String(e instanceof Error ? e.message : e)))
      .finally(() => setLoading(false));
  };

  const ex = resp?.extraction;
  return (
    <div onClick={(e) => e.stopPropagation()}>
      <button className="v3-act" onClick={toggle}>
        <MapPin width={11} height={11} /> {open ? "Hide geolocation" : "Geolocate"}
      </button>
      {open && (
        <div className="v3-cardimg">
          {loading && <span className="v3-imgstatus">analyzing image + matching landmarks…</span>}
          {error && <span className="v3-imgstatus err">{error}</span>}
          {ex && (
            <div className="v3-geo">
              <div className="v3-geo-scene">
                {ex.flood_visible ? "🌊 flood visible · " : ""}{ex.scene}
              </div>
              <div className="v3-geo-tags">
                {ex.features.map((f, i) => (
                  <span key={i} className="v3-chip" title={f.detail}>
                    {f.preset}{f.name_text ? ` “${f.name_text}”` : ""}
                  </span>
                ))}
                {ex.signage.slice(0, 6).map((s, i) => (
                  <span key={`s${i}`} className="v3-chip on" title="legible signage">
                    🪧 {s.slice(0, 30)}
                  </span>
                ))}
              </div>
              {resp!.candidates && resp!.candidates.length > 0 ? (
                <ol className="v3-geo-cands">
                  {resp!.candidates.map((c, i) => (
                    <li key={i} title={c.reasons.join("; ")}>
                      <a href={c.url} target="_blank" rel="noreferrer">{c.name}</a>
                      <span className="v3-geo-meta">
                        {" "}· {c.feature}
                        {c.dist_km != null ? ` · ${c.dist_km} km` : ""} · score {c.score}
                      </span>
                    </li>
                  ))}
                </ol>
              ) : (
                <span className="v3-imgstatus">
                  no matching landmarks among {resp!.n_landmarks_searched ?? 0} searched
                  {resp!.overpass_error ? ` (Overpass: ${resp!.overpass_error})` : ""}
                </span>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const MINI_SPAN_X = 56; // projection units (~0.6° lon at width 1000)

function MiniMap({
  projection, districtPaths, extentD, lat, lon, color,
}: {
  projection: Projection;
  districtPaths: ProjectedFeature[] | null;
  extentD: string | null;
  lat: number;
  lon: number;
  color: string;
}) {
  const cx = projection.x(lon);
  const cy = projection.y(lat);
  const spanY = MINI_SPAN_X * 0.75;
  return (
    <svg
      className="v3-mini"
      viewBox={`${cx - MINI_SPAN_X / 2} ${cy - spanY / 2} ${MINI_SPAN_X} ${spanY}`}
      preserveAspectRatio="xMidYMid slice"
    >
      {districtPaths?.map((f, i) => (
        <path key={i} d={f.path} className="v3-mini-poly" />
      ))}
      {extentD && <path d={extentD} className="v3-extent" fillRule="evenodd" />}
      <circle cx={cx} cy={cy} r={2.6} fill={color} stroke="var(--void)" strokeWidth={0.8} />
    </svg>
  );
}
