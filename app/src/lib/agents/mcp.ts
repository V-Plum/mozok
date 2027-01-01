// Сторонні сервери MCP агентів (AH-165, для Codex — AH-346): вигляд відповідей ядра й запити до нього.
import { call } from "$lib/core.svelte";

export type McpAgent = "claude" | "codex";
export interface McpServer {
  name: string;
  state: "ok" | "auth" | "fail" | "off" | "pending" | "unknown";
  status: string; // текст стану від CLI
  transport: string;
  target: string;
  scope: "user" | "local" | "project" | "plugin" | null;
  editable: boolean;
  removable: boolean;
  can_login: boolean;
  command: string;
  args: string[];
  url: string;
  env: string[]; // лише назви; значень інтерфейс не отримує
  headers: string[];
  args_hidden?: boolean;
  url_hidden?: boolean;
  login?: { started: number; done: number | null; ok: boolean | null; text: string };
}
export interface McpInfo {
  available: boolean;
  servers: McpServer[];
  checked: number | null;
  transports: string[];
  scopes: string[];
  cwd: string;
  error?: string; // чому переліку немає, хоч CLI стоїть
}
/** Верхній рівень — сервери Claude Code; сервери Codex — у codex (старіше ядро його не має). */
export interface McpBoth extends McpInfo { codex?: McpInfo }

export const mcpList = (refresh = false) => call<McpBoth>("/api/v1/mcp" + (refresh ? "?refresh=1" : ""));
export const mcpAdd = (agent: McpAgent | "both", body: Record<string, unknown>) => call<McpBoth>("/api/v1/mcp", { ...body, agent });
export const mcpAction = (agent: McpAgent, name: string, body: { remove?: boolean; login?: boolean; logout?: boolean; update?: Record<string, unknown> }) =>
  call<McpBoth>("/api/v1/mcp/" + name.split("/").map(encodeURIComponent).join("/"), { ...body, agent });
