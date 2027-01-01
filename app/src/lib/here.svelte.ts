// Служба Mozok на цьому ж комп'ютері (AH-322, Linux): встановити її з вікна й увійти власником за паролем адміністратора.
// Розмову з помічником веде оболонка (src-tauri/src/here.rs); сюди вона передає його рядки подією `here`.
import { invoke } from "@tauri-apps/api/core";
import { lang, t } from "./i18n.svelte";
import { loadMode } from "./shell.svelte";

/** password — система питає пароль адміністратора; work — помічник працює; pin, old (ключ відновлення), key (новий ключ) — чекаємо людину. */
type Step = "" | "password" | "work" | "pin" | "old" | "key";
interface Said { say?: string; key?: string; ask?: "key"; wrong?: boolean; pin?: boolean; error?: string; refused?: string; exit?: number; why?: string; state?: string; talk?: number }

export const here = $state({ step: "" as Step, text: "", key: "", wrong: false, error: "" });

let pin: boolean | null = null; // чи є вже PIN: помічник чекає відповіді, а людина ще зберігає ключ
let later = ""; // помилка, що прийшла, доки на екрані ключ відновлення: другого разу його не покажуть
let talk = 0; // номер розмови: рядки попередньої ще можуть прийти, коли людина вже почала нову
let heard = false; // помічник сказав хоч щось: далі збій — не про пароль
let off: (() => void) | null = null;

/** Встановити службу, а якщо вона вже є — лише ввійти. */
export async function hereStart(): Promise<void> {
  Object.assign(here, { step: "password", text: "", key: "", wrong: false, error: "" });
  pin = null;
  later = "";
  heard = false;
  talk = Date.now();
  try {
    const { listen } = await import("@tauri-apps/api/event");
    off ??= await listen<Said>("here", (e) => take(e.payload));
    const install = !(await loadMode()).here?.service; // щойно: попередня спроба могла встановити її й обірватись далі
    await invoke("here_start", { install, uk: lang() === "uk", talk });
  } catch (e) {
    fail(String(e) === "busy" ? t("Попередній запит ще триває. Закрийте вікно з паролем і спробуйте знову.") : String(e));
  }
}

function fail(text: string): void {
  if (here.step === "key") {
    later ||= text;
    return;
  }
  here.error = text;
  here.step = "";
  void loadMode().catch(() => {}); // що тут тепер встановлено: від цього залежить підпис кнопки
}

function take(m: Said): void {
  if (here.step === "" || m.talk !== talk) return; // людина скасувала або про збій уже сказано: решта слів помічника ні до чого
  if (m.exit !== undefined) return ended(m.exit, m.why ?? "");
  heard = true;
  if (m.error) return fail(m.error);
  if (m.refused) return fail(t("Служба відповіла не так, як чекало вікно ({why}). Спробуйте ще раз.", { why: m.refused }));
  if (m.say) here.text = m.say;
  if (m.ask === "key") {
    here.wrong = m.wrong === true;
    here.step = "old";
  } else if (m.key) {
    here.key = m.key;
    here.step = "key";
  } else if (m.pin !== undefined) {
    pin = m.pin;
    if (here.step !== "key") next();
  } else if (here.step === "password") here.step = "work";
}

/** Помічник чекає на PIN: є — лишаємо, який був; немає — питаємо людину. */
function next(): void {
  if (pin === null) here.step = "work";
  else if (pin) void answer({ pin: null });
  else here.step = "pin";
}

export function keySaved(): void {
  here.key = "";
  here.step = "work";
  if (later) fail(later);
  else next();
}

export async function answer(what: { pin: string | null } | { key: string }): Promise<void> {
  here.step = "work";
  await invoke("here_say", what).catch(() => fail(t("Помічник уже завершився. Спробуйте ще раз.")));
}

export function hereStop(): void {
  void invoke("here_stop").catch(() => {});
  here.step = here.error = "";
  void loadMode().catch(() => {});
}

function ended(code: number, why: string): void {
  if (code === 0) return;
  if (!heard && code === 126) fail(t("Пароль адміністратора не введено."));
  else if (!heard && code === 127) fail(t("Система не дала цих прав або не має чим запитати пароль. Можна інакше: команда sudo mozok owner у терміналі дасть посилання для браузера."));
  else if (!heard && code === 2) fail(t("Служба Mozok тут старіша за це вікно. Оновіть її командою sudo mozok update."));
  else fail(t("Не вийшло.") + (why ? " " + why : ""));
}
