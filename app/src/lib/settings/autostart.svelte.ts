// «Запускати разом із Windows»: знає лише оболонка.
import { t } from "$lib/i18n.svelte";
import { toast } from "$lib/shell/toast.svelte";

export const autostart = $state<{ on: boolean | null }>({ on: null }); // null — поза оболонкою або ще невідомо

export function loadAutostart() {
  import("@tauri-apps/plugin-autostart").then((a) => a.isEnabled()).then((v) => (autostart.on = v)).catch(() => {});
}
export async function setAutostart(on: boolean) {
  try {
    const a = await import("@tauri-apps/plugin-autostart");
    await (on ? a.enable() : a.disable());
    autostart.on = await a.isEnabled();
  } catch {
    toast(false, t("Не вдалося змінити автозапуск."));
  }
}
