// Оболонка застосунку й роль комп'ютера (AH-185): сервер веде дім сам, клієнт показує сторінку сервера.
import { invoke } from "@tauri-apps/api/core";

export const inShell = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
const own = typeof location !== "undefined"
  && (location.hostname === "tauri.localhost" || location.protocol === "tauri:" || location.port === "1420");
/** Вікно застосунку, у якому відкрито сторінку іншого комп'ютера. Для ядра це звичайний пристрій мережі. */
export const isClient = inShell && !own;

export type Role = "server" | "client";
export interface ShellMode {
  role: Role | null; url: string; name: string; device: string; core: boolean; quiet: boolean; look: string;
}
export interface FoundServer { name: string; url: string; newer: boolean }

export const shell = $state({
  mode: null as ShellMode | null,
  setup: false, // відкрито вибір ролі або сервера
});

export async function loadMode(): Promise<ShellMode> {
  shell.mode = await invoke<ShellMode>("shell_mode");
  return shell.mode;
}
export const findServers = () => invoke<FoundServer[]>("find_servers");
export const probeServer = (address: string) => invoke<FoundServer>("probe_server", { address });
export const setRole = (role: Role, url = "", name = "") => invoke("set_role", { role, url, name });
export const openServer = () => invoke("open_server");

/** Відкрити вибір ролі й сервера. Клієнт для цього повертається на власну сторінку застосунку. */
export function openSetup(): void {
  if (isClient) invoke("open_setup").catch(() => {});
  else shell.setup = true;
}
