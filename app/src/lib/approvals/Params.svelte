<script lang="ts">
  // Параметри, з якими агент просить виконати дію (AH-335): їх написав він, тож видно всі й дослівно.
  import { t } from "$lib/i18n.svelte";
  let { rows }: { rows: { name: string; value: string; hidden?: boolean }[] } = $props();
</script>

<div class="params selectable"><span class="muted">{t("Параметри:")}</span>
  <dl>{#each rows as r, i (i)}<div><dt>{r.name}</dt><dd class={{ muted: r.hidden }}>{r.hidden ? t("схоже на пароль чи ключ, значення приховано") : r.value || t("(порожньо)")}</dd></div>{/each}</dl></div>

<style>
  .params { margin-top: var(--s2); font-size: 0.9rem; max-height: 12em; overflow-y: auto; overflow-wrap: anywhere; }
  dl { margin: 2px 0 0; }
  dl div { display: flex; gap: var(--s2); }
  dt { color: var(--muted); flex: 0 1 auto; max-width: 45%; }
  dd { margin: 0; flex: 1; white-space: pre-wrap; font-variant-numeric: tabular-nums; }
</style>
