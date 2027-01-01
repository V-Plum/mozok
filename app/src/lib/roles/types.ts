// Власні ролі агентів (AH-302): відповідь /api/v1/roles.
import type { AgentRole } from "$lib/types";

export interface OwnRole {
  id?: string; title: string; note: string; text: string; areas: Record<string, "read" | "act" | "">; cli: string[]; ask: boolean;
  used?: { chats: number; errands: number };
}
export interface RolesInfo {
  own_roles: OwnRole[]; builtin: AgentRole[]; detail: string; changed: boolean; max: number; limits: { title: number; note: number; text: number };
  areas: { id: string; title: string; note: string }[]; cli: { id: string; title: string; note: string }[];
}
