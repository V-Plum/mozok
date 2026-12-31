<script module lang="ts">
  let advanced = $state(false);
</script>

<script lang="ts">
  // Для розробників: де ядро і його токен.
  import { slide } from "svelte/transition";
  import { core } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import Icon from "$lib/ui/Icon.svelte";
</script>

<article class="card glass-2 rise" style:--i={5}>
  <button class="card-head" aria-expanded={advanced} onclick={() => (advanced = !advanced)}>
    <h3>Advanced</h3>
    <span class={["chev", { up: advanced }]}><Icon name="chevron" size={16} /></span>
  </button>
  {#if advanced}
    <div class="adv" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
      <div class="field"><span>{t("Адреса ядра")}</span><code class="selectable">{core.info.url}</code></div>
      <div class="field"><span>{t("Файл токена")}</span><code class="selectable">{core.info.token_file}</code></div>
      <div class="field"><span>{t("З'єднання")}</span><span>{core.online ? t("є") : t("немає")}</span></div>
    </div>
  {/if}
</article>

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .card-head {
    display: flex; align-items: center; gap: var(--s3); width: 100%; padding: var(--s4) var(--s4);
    border: 0; background: none; text-align: left; transition: background var(--t-fast) var(--ease);
  }
  .card-head:hover { background: var(--hover); }
  .card-head h3 { flex: 1; }
  .chev { color: var(--faint); transition: transform var(--t-fast) var(--ease); }
  .chev.up { transform: rotate(90deg); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  .adv { padding: 0 var(--s4) var(--s3); display: grid; gap: var(--s1); }
  code { font-family: "Cascadia Mono", Consolas, monospace; font-size: var(--f-xs); color: var(--muted); }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
    .card-head { flex-wrap: wrap; }
  }
</style>
