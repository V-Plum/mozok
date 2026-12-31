// Тиша сповіщень: меню в шапці, картка в «Налаштуваннях» і трей роблять одне й те саме.
import { core, setMute, why } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";
import { clock } from "./time";
import { toast } from "./toast.svelte";

export const muteMenu = $state({ open: false });

export function muteText(): string {
  const st = core.state;
  return !st?.mute.active ? t("Сповіщення увімкнено")
      : st.mute.until ? t("Без сповіщень до {t}", { t: clock(st.mute.until) }) : t("Без сповіщень");
}
// На телефоні коротко: головне — чи тихо й доки.
export function muteShort(): string {
  const st = core.state;
  return !st?.mute.active ? t("Увімкнено") : st.mute.until ? t("Тиша до {t}", { t: clock(st.mute.until) }) : t("Тиша");
}
export async function mute(minutes: number | null) {
  muteMenu.open = false;
  try {
    await setMute(minutes);
  } catch (e) {
    toast(false, why(e, t("Не вдалося змінити Mute: ядро не відповіло.")));
  }
}
