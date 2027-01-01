// Дані (AH-160): модель будинку, колектор, база, закономірності.

// Дані (AH-160): модель будинку, колектор, база.
export interface ModelArea {
  id: string;
  name: string;
  kind: string;
  risk: string;
  devices: number;
  entities: number;
  roles: Record<string, number>;
}
export interface ModelDiffItem {
  id: string;
  name: string;
  zone?: string;
  role?: string;
  was?: string;
  now?: string;
}
export interface ModelCheck {
  at: number;
  total: number;
  added: ModelDiffItem[];
  removed: ModelDiffItem[];
  moved: ModelDiffItem[];
  rerole: ModelDiffItem[];
  areas_new: string[];
  areas_gone: string[];
  devices_added: number;
  devices_removed: number;
}
export interface ModelInfo {
  available: boolean;
  root: string;
  changed?: number | null;
  floors: { id: string; name: string; level: number | null; areas: ModelArea[] }[];
  presence?: { ok: number; unavailable: number; missing: number } | null;
  totals: { areas?: number; devices?: number; entities?: number; roles?: Record<string, number> };
  check: ModelCheck | null;
  busy: boolean;
}
export interface ModelEntity {
  id: string;
  name: string;
  zone: string;
  zone_name: string;
  role: string;
  dc: string | null;
  device: string;
  ha: "ok" | "unavailable" | "missing" | "unknown";
}
export interface CollectorInfo {
  enabled: boolean;
  installed?: boolean; // чи є в теці дому програма, яка збирає події
  health: string | null;
  last_error: string | null;
  telemetry: Record<string, number | boolean | null | Record<string, number>>; // skips — причини відсіву: причина → скільки
  paused: { paused: boolean; by: string; at: number } | null;
  settings: {
    retention_days: number | null; cap_gb: number | null; free_floor_gb: number | null; heartbeat_sec: number | null;
    flush_sec: number | null; backfill_max_sec: number | null; roles: string[]; energy: number; extra_domains: string[];
    bands?: Record<string, number>;
  };
  hourly: { t: number; n: number }[];
}
export interface StoreInfo {
  dir: string;
  files: number;
  bytes: number;
  other_bytes: number;
  oldest: string | null;
  newest: string | null;
  days_count: number;
  today_bytes: number;
  avg_day_bytes: number;
  days: { day: string; bytes: number }[];
  free_bytes: number | null;
  disk_bytes: number | null;
  retention_days: number | null;
  cap_bytes: number | null;
  free_floor_bytes: number | null;
  year_bytes: number | null;
  verified?: StoreVerify | null;
  verifying?: boolean;
  export_dir?: string;
}
// AH-172
export interface StoreVerify {
  at: number; files: number; records: number; bytes: number; ok: boolean;
  bad: { file: string; error: "read" | "json" | "empty"; detail?: string }[];
  missing_days: string[];
}
export interface StoreExport { file: string; dir: string; records: number; bytes: number }
export interface ZoneEntity { id: string; name: string; role: string; ha: "ok" | "unavailable" | "missing" | "unknown" }
export interface ModelZone {
  id: string; name: string; kind: string; risk: string;
  devices: { name: string; model: string; entities: ZoneEntity[] }[];
  loose: ZoneEntity[];
}
export interface CollectorTunables { roles: string[]; extra_domains: string[]; retention_days: number | null; bands: Record<string, number> }
export interface CollectorSettings {
  current: CollectorTunables; defaults: CollectorTunables; changed: string[];
  roles_known: string[]; domains_known: string[];
  limits: { retention_days: [number, number]; bands: Record<string, [number, number]> };
}
export type CollectorPatch = Partial<CollectorTunables> | { reset: true };
export interface CollectorPlan {
  clean: Partial<CollectorTunables>; risk: "safe" | "confirm" | "dangerous"; dropped: string[];
  purge: { files: number; bytes: number; of_files: number; keeps_from: string | null } | null;
  retention: { was: number | null; now: number | null };
}
export interface CollectorSettingsResult { settings: CollectorSettings; collector: CollectorInfo }
export interface HeatInfo {
  days: number[];
  values: (number | null)[][];
}
export interface SliceInfo {
  dimension: string;
  hours: number;
  total: number;
  top: { key: string | null; count: number }[];
}
export interface PatternSide {
  eid: string;
  state: string;
  name: string | null;
  zone: string | null;
  role: string | null;
}
export interface PatternsInfo {
  at: number;
  hours: number;
  candidates: {
    a: PatternSide; b: PatternSide; support: number; p_b_given_a: number; lift: number; median_lag_s: number;
    spatial: string; already_automated: boolean | null;
  }[];
}
