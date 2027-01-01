<script lang="ts">
  // Вкладки налаштувань у шапці (AH-357): порожніх не показуємо.
  import { t } from "$lib/i18n.svelte";
  import { openTab, place, shown, TAB_TITLE, TABS } from "$lib/settings/places.svelte";
  import Seg from "$lib/ui/Seg.svelte";
</script>

<Seg value={shown()} label={t("Налаштування")} onchange={openTab} options={TABS.filter((x) => !place.empty.includes(x)).map((x) => [x, TAB_TITLE[x]()] as const)} />
