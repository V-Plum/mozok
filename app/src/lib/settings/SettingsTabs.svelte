<script lang="ts">
  // Вкладки налаштувань у шапці (AH-357): порожніх не показуємо.
  import { t } from "$lib/i18n.svelte";
  import { openTab, shown, TAB_TITLE, tabs } from "$lib/settings/places.svelte";
  import Seg from "$lib/ui/Seg.svelte";
</script>

<Seg value={shown()} label={t("Налаштування")} onchange={openTab} options={tabs().map((x) => [x, TAB_TITLE[x]()] as const)} />
