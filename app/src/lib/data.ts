// Сторінка «Дані»: модель будинку, колектор і база — запити до ядра.
import { call, ApiError } from "./core.svelte";
import type { CollectorInfo, HeatInfo, ModelEntity, ModelInfo, PatternsInfo, SliceInfo, StoreInfo } from "./types";

export async function dataModel(): Promise<ModelInfo> {
  return call<ModelInfo>("/api/v1/data/model");
}
export async function dataEntities(q: string, zone: string, role: string): Promise<{ total: number; items: ModelEntity[] }> {
  const p = new URLSearchParams({ q, zone, role, limit: "200" });
  return call("/api/v1/data/model/entities?" + p);
}
export async function dataModelCheck(): Promise<ModelInfo> {
  return call<ModelInfo>("/api/v1/data/model/check", {});
}
export async function dataModelRegenerate(): Promise<ModelInfo> {
  return call<ModelInfo>("/api/v1/data/model/regenerate", { confirmed: true });
}
export async function dataCollector(): Promise<CollectorInfo> {
  return call<CollectorInfo>("/api/v1/data/collector");
}
export async function dataCollectorPause(paused: boolean): Promise<CollectorInfo> {
  return call<CollectorInfo>("/api/v1/data/collector/pause", { paused, confirmed: true });
}
export async function dataStore(): Promise<StoreInfo> {
  return call<StoreInfo>("/api/v1/data/store");
}
export async function dataHeat(days = 7): Promise<HeatInfo> {
  return call<HeatInfo>(`/api/v1/data/heat?days=${days}`);
}
export async function dataSlice(dimension: string, hours: number, zone = "", role = ""): Promise<SliceInfo> {
  return call<SliceInfo>(`/api/v1/data/slice?dimension=${dimension}&hours=${hours}&top=20&zone=${encodeURIComponent(zone)}&role=${encodeURIComponent(role)}`);
}
// AH-172: зона з пристроями, налаштування колектора, цілість і експорт бази
export async function dataZone(id: string): Promise<import("./types").ModelZone> {
  return call(`/api/v1/data/model/zone?id=${encodeURIComponent(id)}`);
}
export async function dataSettings(): Promise<import("./types").CollectorSettings> {
  return call("/api/v1/data/collector/settings");
}
/** Без згоди: або зміну застосовано (applied), або ядро повертає план — що зміниться й що потребує підтвердження. */
export async function dataSettingsTry(patch: import("./types").CollectorPatch): Promise<
  { applied: import("./types").CollectorSettingsResult } | { plan: import("./types").CollectorPlan }> {
  try {
    return { applied: await call("/api/v1/data/collector/settings", { patch }) };
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && e.data.plan) return { plan: e.data.plan as import("./types").CollectorPlan };
    throw e;
  }
}
/** Після згоди в діалозі; для скорочення терміну ядро звіряє введене число днів. */
export async function dataSettingsApply(patch: import("./types").CollectorPatch, plan: import("./types").CollectorPlan): Promise<import("./types").CollectorSettingsResult> {
  return call("/api/v1/data/collector/settings", { patch, confirmed: true, confirm: String(plan.retention.now) });
}
export async function dataVerify(): Promise<import("./types").StoreVerify> {
  return call("/api/v1/data/store/verify", {});
}
export async function dataExport(hours: number, zone: string, role: string, format: "csv" | "parquet"): Promise<import("./types").StoreExport> {
  return call("/api/v1/data/store/export", { hours, zone, role, format });
}
export async function dataPatterns(hours: number, automated: boolean, refresh = false): Promise<PatternsInfo> {
  return call<PatternsInfo>(`/api/v1/data/patterns?hours=${hours}${automated ? "&automated=1" : ""}${refresh ? "&refresh=1" : ""}`);
}
