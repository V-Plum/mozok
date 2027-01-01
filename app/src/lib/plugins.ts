// Плагіни дому: що віддає й приймає /api/v1/plugins (AH-159, AH-189).
import { call } from "./core.svelte";
import { lang } from "./i18n.svelte";

export type SettingValue = string | number | boolean | null;
export interface PluginField {
  key: string; title: string; type: "text" | "number" | "flag" | "choice"; hint: string; unit: string; required: boolean; whole: boolean;
  min: number | null; max: number | null; options: { value: string; title: string }[]; default: SettingValue; value: SettingValue;
}
export interface PluginRow {
  id: string; name: string; version: string; summary: string; author: string; has_code: boolean; trusted: boolean; enabled: boolean;
  changed: boolean; restart: boolean; error: string | null; checks?: number; actions?: number; jobs?: number; engines?: number;
  settings?: PluginField[]; missing?: string[]; unfit?: string[]; en?: Record<string, string>;
}
export interface PluginOffer { id: string; name: string; version: string; summary: string; en: Record<string, string> }
export interface PluginsInfo {
  folder: string; api: number; plugins: PluginRow[]; offers?: PluginOffer[]; unsigned?: boolean; stray?: boolean; unreadable?: boolean; ignored?: string[]; sealed?: boolean;
}

const one = (id: string, body: unknown): Promise<PluginsInfo> => call("/api/v1/plugins/" + encodeURIComponent(id), body);
export const plugins = (): Promise<PluginsInfo> => call("/api/v1/plugins");
export const pluginsReset = (): Promise<PluginsInfo> => call("/api/v1/plugins", { reset: true });
export const pluginAdd = (id: string): Promise<PluginsInfo> => call("/api/v1/plugins", { add: id });
export const pluginSet = (id: string, enabled: boolean) => one(id, { enabled });
export const pluginTrust = (id: string, trusted: boolean) => one(id, { trusted });
export const pluginSettings = (id: string, settings: Record<string, SettingValue>) => one(id, { settings });

/** Слова автора плагіна: англійською — з його ж перекладу, бо вимкненого плагіна ядро ще не читало. */
export const words = (p: { en?: Record<string, string> }, s: string): string => (lang() === "en" && typeof p.en?.[s] === "string" ? p.en[s] : s);
