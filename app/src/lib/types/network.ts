// Мережа (AH-181) і стан пристроїв: роутери, клієнти, безпека, батарейки.
import type { Features } from "../types";

// Мережа (AH-181): поля, яких роутер не знає, — null
export interface NetRadio { band: string; channel: number | null; width: number | null; power: number | null; power_mode: string | null; min_signal: number | null; busy: number | null; clients: number | null }
export interface NetDevice {
  id: string; name: string; kind: "gateway" | "ap" | "switch" | "other"; model: string; ip: string | null; state: "online" | "busy" | "offline";
  uptime: number | null; version: string; update: string | null; clients: number | null; radios: NetRadio[];
}
export interface NetClient {
  id: string; name: string; ip: string | null; wired: boolean; device: string | null; port: string | null; band: string | null; channel: number | null;
  signal: number | null; uptime: number | null; pinned: string | null; network: string | null; vendor: string; device_name?: string | null;
}
export interface NetWan { id: string; name: string; up: boolean; ip: string | null; latency: number | null; availability: number | null; speed: number | null }
export interface NetRouter {
  id: string; type: string; type_title: string; url: string; user: string; name: string; model: string; version: string; caps: string[];
  error: string; at: number | null; plain: boolean; devices: NetDevice[]; clients: NetClient[]; wan: NetWan[];
}
export interface NetTrouble { id: string; router: string; name: string; drops: number; weak: number; online: boolean; signal: number | null; reason: string }
export interface NetIgnored { id: string; name: string; comment: string; at: number | null; by: string; drops: number; dropping: boolean; online: boolean | null }
export interface SecurityInfo {
  findings: { id: string; state: "warn" | "note" | "ok"; title: string; detail: string; device?: string }[];
  gaps: { title: string }[]; at: number | null; new: number; settle_days: number;
}
export interface BatteryRow { id: string; name: string; area: string; level: number | null; state: "now" | "soon" | "later" | "ok"; days: number | null; replaced: number | null; type: string; charge?: boolean }
export interface DeviceHealthInfo {
  batteries: BatteryRow[]; silent: { id: string; name: string; area: string; since: number; battery: boolean; level: number | null; flat: boolean; charge?: boolean }[];
  links: { id: string; name: string; area: string; lqi: number; before: number | null; worse: boolean }[];
  buy: { type: string; n: number; names: string[] }[]; muted: { id: string; name: string; at: number | null }[]; gaps: { title: string }[]; at: number | null;
}
export interface NetType { id: string; title: string; fields: string[]; labels?: Record<string, string>; hint: string }
export interface NetInfo { routers: NetRouter[]; types: NetType[]; trouble: NetTrouble[]; ignored?: NetIgnored[]; trouble_at: number | null; features?: Features }
export interface NetEvent { at: string; kind: "connected" | "disconnected" | "roamed" | "device" | "other"; device_name?: string; to_name?: string; signal?: number; lasted?: number }
export interface NetDiagnosis {
  client: NetClient; online: boolean; drops: number; roams: number; days: number; own_log: boolean;
  findings: { level: "cause" | "warn" | "info" | "ok"; title: string; detail: string }[]; events: NetEvent[]; ignored?: NetIgnored | null;
}
