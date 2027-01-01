// Майстер першого запуску (AH-183), під'єднання дому, захищене від агентів і профіль.
import type { OwnRole, RoleWords } from "../roles/types";
import type { Features } from "../types";

// Майстер першого запуску (AH-183)
export interface SetupVm { path: string; name: string; running: boolean; ha: boolean; memory_mb: string; network: string }
/** Що небезпечно вмикати (AH-256): кандидати за назвами й записи списку, закритого від агентів. */
export interface ProtectInfo {
  groups: { id: string; title: string }[];
  candidates: { id: string; name: string; group: string; protected: boolean; by_pattern: boolean; new: boolean }[];
  extra: { pattern: string; name: string; exact: boolean; matches: number | null }[];
  reviewed: number | null; new: number; protected: number; error: string | null; broken: boolean;
  /** lost — записів у файлі не прочитано; hidden — кандидатів не вмістилось; stale — записів, яким зараз нічого не відповідає. */
  lost: number; hidden: number; stale: number;
  /** Налаштування пристроїв і камер, яких не підказуємо (старіше ядро поля не має). */
  settings?: { id: string; name: string }[];
  /** unsigned — список змінено не через Mozok; vanished — його файл зник; sealed — файл із печаткою; over — записи config.yaml понад межу. */
  unsigned?: boolean; vanished?: boolean; sealed?: boolean; over?: string[]; digest?: string;
}
export interface SetupStep {
  id: "agent" | "home" | "vm" | "protect" | "heartbeat" | "autostart" | "alerts" | "assistant";
  title: string; summary: string; detail: string; optional: boolean;
  state: "done" | "todo" | "error" | "skipped" | "wait" | "na";
  installed?: boolean; signed_in?: boolean; codex?: { installed: boolean; signed_in: boolean; checking: boolean; note: string }; ready?: boolean | string[]; // агент; ready — ще й помічник
  vms?: SetupVm[]; chosen?: string; found?: boolean; job?: { state: "running" | "done" | "failed"; detail: string; pct: number } | null; // машина
  options?: string[];                                                           // серцебиття: служби notify.*
  by_link?: boolean;                                                            // CLI стоїть на сервері без браузера
  missing?: string[]; name?: string; via?: "session" | "chat"; paused?: boolean; can_chat?: boolean; lights?: boolean; buttons?: boolean;                                            // помічник
}
export interface PreflightItem {
  id: "machine" | "sandbox" | "agent" | "ports" | "home" | "disk" | "antivirus"; title: string; state: "ok" | "info" | "warn" | "bad"; detail: string; note?: string;
  fix?: { label: string; action?: string; params?: Record<string, unknown>; step?: SetupStep["id"] };
}
/** Що у файлі профілю (AH-218) — без ключів. Рядки «назва → куди, якою командою чи який дозвіл». */
export interface ProfileSummary {
  app: string; made: number | null; home: string; routers: string[]; backups: string[]; jobs: string[]; errands: string[];
  rules: string[]; plugins: string[]; protected: number; telegram: boolean; secrets: number;
  free_jobs: string[]; mqtt: string; checks: string[]; ignored: string[]; chat: string; errand_allow: string;
  voice: string; muted: string[]; errand_rules: string[];
  /** AH-350: власні ролі доручень; homeless — доручення, роль яких доведеться вибрати самому, roles_why — чому ролей із файла тут не буде. */
  own_roles: OwnRole[]; role_words: RoleWords | null; homeless: string[]; roles_why: string;
}
export interface SetupInfo {
  fresh?: boolean;                 // тут ще нічого не налаштовано: можна прийняти профіль з іншого комп'ютера
  moving?: boolean;                // профіль прийнято, він чекає перезапуску ядра
  cancelled?: boolean;             // його вже скасовано: перезапуск лише поверне все, як було
  preflight?: { state: "ok" | "warn" | "bad"; items: PreflightItem[]; problems: number };
  active: boolean; steps: SetupStep[]; next: SetupStep["id"] | null; left: number; focus: SetupStep["id"] | null;
  chat: string | null; terminal: string | null; terminal_for?: string; tested: number | null; result?: string; demo?: { state: "off" | "starting" | "on"; error: string } | null;
  pair: { bot: string; code: string; private: boolean; found: string | null } | null;
}
export interface HomeInfo {
  configured: boolean; url: string; kind: "os" | "supervised" | "container" | "core" | null; kind_title: string; name: string;
  version: string; admin: boolean | null; own_token: boolean; login?: boolean; refused?: string; supervisor: boolean; token_page: string; features: Features;
}
export interface HomeLogin { state: "none" | "waiting" | "checking" | "done" | "error"; error: string; open?: string; url?: string; opened?: boolean }
export interface FoundHome { url: string; name: string; version: string }
