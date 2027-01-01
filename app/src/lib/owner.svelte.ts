// Вхід власника з браузера (AH-317): посилання `#owner=…` з консолі сервера, там, де вікна застосунку немає.
import { call, core, isWeb, paired } from "./core.svelte";

/** open — показуємо екран входу власника; secret — те, що принесло посилання. */
export const entry = $state({ open: false, secret: "" });

/** Секрет із вставленого тексту: усе посилання або лише його кінець. */
export function secretOf(text: string): string {
  return (/#owner=([\w-]+)/.exec(text)?.[1] ?? text.trim()).replace(/[^\w-]/g, "");
}

/** Посилання забираємо з адреси одразу: в історії й закладках йому не місце. Вхід — лише кнопкою. */
function takeLink(): void {
  if (!location.hash.startsWith("#owner=")) return;
  entry.secret = secretOf(location.hash);
  entry.open = true;
  history.replaceState(history.state, "", location.pathname + location.search);
}
export function watchOwnerLink(): () => void {
  if (!isWeb) return () => {};
  takeLink();
  addEventListener("hashchange", takeLink);
  return () => removeEventListener("hashchange", takeLink);
}

const nap = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Увійти за секретом. `show` отримує цифри, які має підтвердити консоль; далі чекаємо її відповіді, доки `going()`. */
export async function ownerEnter(secret: string, name: string, show: (check: string) => void, going: () => boolean): Promise<void> {
  const { ticket, check } = await call<{ ticket: string; check: string }>("/api/v1/web/owner", { secret, name });
  show(check);
  while (going()) {
    const r = await call<{ state: "wait" | "in"; device_key?: string }>("/api/v1/web/owner", { ticket }, 10000).catch((e) => {
      if (e?.status) throw e;
      return { state: "wait" as const, device_key: undefined }; // мережа моргнула: питаємо далі
    });
    if (r.state === "in") {
      entry.open = false;
      entry.secret = "";
      core.web.paired = null;
      paired(r.device_key ?? "");
      return;
    }
    await nap(1500);
  }
}
