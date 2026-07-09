// Typed client for the v3 incident-monitor API (api/v3.py).

export type TriageState = "pending" | "verified" | "rejected" | "need_more";
export type SarFlag = "inside" | "outside" | "no_extent" | "no_location";

export interface Report {
  id: string;
  source: string;
  title: string;
  snippet: string;
  publisher: string;
  url: string | null;
  media_url: string | null;
  date: string | null; // ISO
  ts: number | null; // epoch seconds
  district: string | null; // geojson spelling (Chattogram, Cumilla, …)
  lat: number | null;
  lon: number | null;
  placement: "exact" | "district" | null;
  state: TriageState;
  sar: SarFlag;
}

export interface ReportsResp {
  window: { start?: string; end?: string };
  count: number;
  reports: Report[];
  generated_at: string;
}

export interface LaneSetup {
  status: "ok" | "action" | "off";
  message: string;
  fix?: string;
}

export interface Lane {
  key: string;
  freshness_ts: number | null;
  warn_after: number;
  setup: LaneSetup;
}

export interface Snapshot {
  targets: { reports: number; with_images: number; verified: number; districts: number };
  lanes: Lane[];
  sar: { freshness_ts: number | null; warn_after: number };
  event_state: string;
  reb_state: string;
  missing_data: string[];
  watchlist_rows: number;
}

export interface GeoFeature {
  type: "Feature";
  properties: Record<string, unknown>;
  geometry: { type: string; coordinates: unknown };
}

export interface FeatureCollection {
  type: "FeatureCollection";
  features: GeoFeature[];
}

export interface ImageryLayer {
  url: string;
  window?: [string, string]; // S1 composite window
  scenes?: number;
  date?: string; // S2 acquisition
  cloud?: number | null;
  days_from_anchor?: number;
  stats_ha?: { receded: number; new_water: number; permanent: number };
  before_window?: [string, string];
  after_window?: [string, string];
}

export interface ImageryResp {
  available: boolean;
  reason?: string;
  bbox?: [number, number, number, number];
  layers?: Record<string, ImageryLayer | null>;
  errors?: Record<string, string>;
}

export interface GeolocateResp {
  available: boolean;
  reason?: string;
  extraction?: {
    scene: string;
    flood_visible: boolean;
    features: { preset: string; detail: string; name_text: string | null }[];
    signage: string[];
  };
  n_landmarks_searched?: number;
  overpass_error?: string | null;
  candidates?: {
    name: string;
    feature: string;
    lat: number;
    lon: number;
    dist_km: number | null;
    url: string;
    score: number;
    reasons: string[];
  }[];
}

async function get<T>(path: string): Promise<T> {
  const r = await fetch(`/api/v3${path}`);
  if (!r.ok) throw new Error(`${r.status} ${r.statusText} on ${path}`);
  return r.json() as Promise<T>;
}

export const v3api = {
  health: () => get<{ ok: boolean; batch_store: boolean }>("/health"),
  reports: () => get<ReportsResp>("/reports"),
  snapshot: () => get<Snapshot>("/snapshot"),
  geo: (layer: "districts" | "divisions" | "upazilas" | "extent") =>
    get<FeatureCollection>(`/geo/${layer}`),
  imagery: (
    bbox: [number, number, number, number],
    start: string,
    end: string,
    layers: string,
  ) =>
    get<ImageryResp>(
      `/imagery?bbox=${bbox.map((v) => v.toFixed(4)).join(",")}` +
      `&start=${start}&end=${end}&layers=${layers}`,
    ),
  geolocate: async (imageUrl: string, lat: number, lon: number) => {
    const r = await fetch("/api/v3/geolocate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image_url: imageUrl, lat, lon }),
    });
    if (!r.ok) throw new Error(`geolocate failed: ${r.status}`);
    return r.json() as Promise<GeolocateResp>;
  },
  triage: async (id: string, state: TriageState) => {
    const r = await fetch("/api/v3/triage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, state }),
    });
    if (!r.ok) throw new Error(`triage failed: ${r.status}`);
    return r.json() as Promise<{ ok: boolean }>;
  },
};

// ─── shared selection model (design doc §3) ────────────────────────────────

export interface Selection {
  days: number | null; // time window; null = all
  district: string | null;
  source: string | null;
  state: TriageState | null;
}

export const EMPTY_SELECTION: Selection = {
  days: null,
  district: null,
  source: null,
  state: null,
};

/** Every panel is a pure view over reports.filter(selection). `ignore` lets
 * KPI chips count their own dimension without self-filtering. */
export function applySelection(
  reports: Report[],
  sel: Selection,
  ignore: Array<keyof Selection> = [],
): Report[] {
  const cutoff =
    sel.days != null && !ignore.includes("days")
      ? Date.now() / 1000 - sel.days * 86_400
      : null;
  return reports.filter((r) => {
    if (cutoff != null && (r.ts == null || r.ts < cutoff)) return false;
    if (sel.district && !ignore.includes("district") && r.district !== sel.district)
      return false;
    if (sel.source && !ignore.includes("source") && r.source !== sel.source)
      return false;
    if (sel.state && !ignore.includes("state") && r.state !== sel.state)
      return false;
    return true;
  });
}

export function parseSelection(hash: string): Selection {
  const q = hash.split("?")[1] ?? "";
  const p = new URLSearchParams(q);
  const days = p.get("days");
  const state = p.get("state");
  return {
    days: days ? Number(days) || null : null,
    district: p.get("district"),
    source: p.get("source"),
    state:
      state && ["pending", "verified", "rejected", "need_more"].includes(state)
        ? (state as TriageState)
        : null,
  };
}

export function selectionToHash(sel: Selection): string {
  const p = new URLSearchParams();
  if (sel.days != null) p.set("days", String(sel.days));
  if (sel.district) p.set("district", sel.district);
  if (sel.source) p.set("source", sel.source);
  if (sel.state) p.set("state", sel.state);
  const q = p.toString();
  return q ? `#/v3?${q}` : "#/v3";
}

// ─── shared visual encodings (design doc §7 rule 1: hue = state, only) ─────

export const STATE_COLOR: Record<TriageState, string> = {
  pending: "var(--warning)",
  verified: "var(--success)",
  rejected: "var(--text-muted)",
  need_more: "var(--purple)",
};

export const STATE_LABEL: Record<TriageState, string> = {
  pending: "Pending",
  verified: "Verified",
  rejected: "Rejected",
  need_more: "Need more",
};

export function freshnessLabel(ts: number | null): string {
  if (ts == null) return "never";
  const age = Date.now() / 1000 - ts;
  if (age < 60) return `${Math.floor(age)} s ago`;
  if (age < 3600) return `${Math.floor(age / 60)} min ago`;
  if (age < 86_400) return `${Math.floor(age / 3600)} h ago`;
  return `${Math.floor(age / 86_400)} d ago`;
}

export function freshnessColor(ts: number | null, warnAfter: number): string {
  if (ts == null) return "var(--text-muted)";
  const age = Date.now() / 1000 - ts;
  if (age < warnAfter) return "var(--success)";
  if (age < warnAfter * 4) return "var(--warning)";
  return "var(--danger)";
}
