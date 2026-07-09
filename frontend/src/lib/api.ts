// Typed client for the FastAPI backend (proxied at /api in dev).

export interface FloodEvent {
  event_id: string;
  admin: string;
  start: string;
  end: string;
  area_km2: number;
  bbox: [number, number, number, number]; // w, s, e, n
  centroid: [number, number];
  hydrology_count: number;
  weather_count: number;
  gdelt_count: number;
  youtube_count: number;
  osm_count: number;
  has_hydrology: boolean;
  has_weather: boolean;
  has_gdelt: boolean;
  has_youtube: boolean;
  has_osm: boolean;
  has_sar: boolean;
}

export interface Posture {
  risk: string;
  needle: number;
  color: string; // token name: danger|orange|success|muted|warning
  status: string;
}

export interface Overview {
  event: FloodEvent | null;
  posture: Posture;
  severity_counts: Record<string, number>;
  gauge_total: number;
  flooding_gauges: number;
  area_km2: number;
  flood_area_km2: number | null;
  exposed_pop: number | null;
}

export interface Hydrology {
  event_id?: string;
  dates: string[];
  values: number[];
  alarm: number | null;
  unit: string;
  now: number | null;
}

export interface Weather {
  event_id?: string;
  dates: string[];
  precipitation: number[];
  et0: number[];
  total: number;
  unit: string;
}

export interface TableResp {
  name: string;
  table?: string;
  columns: string[];
  lead: string[];
  rows: Record<string, unknown>[];
  count: number;
}

export interface Gauge {
  gaugeId: string;
  lat: number;
  lon: number;
  severity: string;
  severity_rank: number;
  level: "high" | "norm";
  forecastTrend: string | null;
  qualityVerified: boolean | null;
}

export interface GaugesResp {
  event_id: string | null;
  bbox: [number, number, number, number] | null;
  gauges: Gauge[];
}

export interface Alert {
  sev: "crit" | "warn" | "info";
  ic: string;
  title: string;
  meta: string;
  time: string;
}

export interface SkillJob {
  skill: string;
  event_id: string;
  state: "running" | "done" | "error";
  started_at: string;
  finished_at: string | null;
  rows: number | null;
  deleted_rows?: number;
  error: string | null;
}

async function get<T>(path: string): Promise<T> {
  const r = await fetch(`/api${path}`);
  if (!r.ok) throw new Error(`${r.status} ${r.statusText} on ${path}`);
  return r.json() as Promise<T>;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail).catch(() => null);
    throw new Error(detail ?? `${r.status} ${r.statusText} on ${path}`);
  }
  return r.json() as Promise<T>;
}

export const api = {
  health: () => get<{ ok: boolean; gpkg_exists: boolean; flood_key: boolean }>("/health"),
  events: () => get<{ events: FloodEvent[] }>("/events"),
  overview: (id?: string) => get<Overview>(`/overview${id ? `?event_id=${id}` : ""}`),
  hydrology: (id?: string) => get<Hydrology>(`/hydrology${id ? `?event_id=${id}` : ""}`),
  weather: (id?: string) => get<Weather>(`/weather${id ? `?event_id=${id}` : ""}`),
  gauges: (id?: string) => get<GaugesResp>(`/gauges${id ? `?event_id=${id}` : ""}`),
  alerts: (id?: string) => get<{ alerts: Alert[] }>(`/alerts${id ? `?event_id=${id}` : ""}`),
  table: (name: string, id?: string) =>
    get<TableResp>(`/table?name=${name}${id ? `&event_id=${id}` : ""}`),
  runSkill: (skill: string, eventId: string) =>
    post<{ job: SkillJob }>("/skill/run", { skill, event_id: eventId }),
  skillJobs: (eventId: string) =>
    get<{ jobs: SkillJob[] }>(`/skill/jobs?event_id=${eventId}`),
};
