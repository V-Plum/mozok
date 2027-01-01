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
  note?: string; // перелік є, але не все про нього відомо
  own_login?: boolean; // false — входити на сервери звідси не можна
  agent?: McpAgent; // чий перелік; старіше ядро не каже й знає лише Claude Code
}
/** Переліки, які прочитано; null — такого агента ядро не знає. */
export type McpLists = { claude?: McpInfo | null; codex?: McpInfo | null };

// Кожного агента питаємо окремо: той, чий сервер завис, не має ховати іншого.
export const mcpList = async (agent: McpAgent, how: "" | "quick" | "refresh" = ""): Promise<McpInfo | null> => {
  const got = await call<McpInfo>(`/api/v1/mcp?agent=${agent}${how ? `&${how}=1` : ""}`);
  return agent === "claude" || got.agent === agent ? got : null;
};
const lists = (got: McpInfo | McpLists): McpLists => ("servers" in got ? { claude: got } : (got as McpLists));
export const mcpAdd = async (agent: McpAgent | "both", body: Record<string, unknown>) => lists(await call<McpInfo | McpLists>("/api/v1/mcp", { ...body, agent }));
export const mcpAction = async (agent: McpAgent, name: string, body: { remove?: boolean; login?: boolean; logout?: boolean; update?: Record<string, unknown> }) =>
  lists(await call<McpInfo | McpLists>("/api/v1/mcp/" + name.split("/").map(encodeURIComponent).join("/"), { ...body, agent }));
