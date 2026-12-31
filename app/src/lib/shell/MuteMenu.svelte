<script lang="ts">
  // Кнопка сповіщень у шапці: чи тихо зараз і на скільки вимкнути.
  import { fly } from "svelte/transition";
  import { t } from "$lib/i18n.svelte";
  import { phone } from "$lib/phone.svelte";
  import type { SystemState } from "$lib/types";
  import Icon from "$lib/ui/Icon.svelte";
  import { mute, muteMenu, muteShort, muteText } from "./mute.svelte";
  import { untilMorning } from "./time";

  let { st }: { st: SystemState } = $props();
</script>

<div class="mute">
  <button class={["pill", { on: st.mute.active }]} aria-expanded={muteMenu.open} aria-label={muteText()} title={muteText()}
          onclick={() => (muteMenu.open = !muteMenu.open)}>
    <Icon name={st.mute.active ? "belloff" : "bell"} size={16} />
    <span class="num">{phone.current ? muteShort() : muteText()}</span>
  </button>
  {#if muteMenu.open}
    <div class="menu glass-3" transition:fly={{ y: -4, duration: 140 }}>
      {#if st.mute.active}
        <button onclick={() => mute(null)}>{t("Увімкнути сповіщення")}</button>
      {/if}
      <button onclick={() => mute(60)}>{t("Без сповіщень на годину")}</button>
      <button onclick={() => mute(untilMorning())}>{t("До 08:00")}</button>
      <button onclick={() => mute(0)}>{t("Поки не ввімкну")}</button>
      <p class="muted">{t("«Home Assistant не відповідає» прийде й під час тиші.")}</p>
    </div>
  {/if}
</div>

<style>
  .mute { position: relative; z-index: 6; }
  .pill {
    display: flex; align-items: center; gap: var(--s2); padding: var(--s1) var(--s4); min-height: 36px;
    border: 0; border-radius: 999px; background: var(--hover); color: var(--muted);
    transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .pill:hover { color: var(--text); }
  .pill.on { background: color-mix(in oklch, var(--warn) 18%, transparent); color: var(--text); }
  .menu {
    position: absolute; right: 0; top: calc(100% + 6px); width: 260px; padding: var(--s1);
    border-radius: var(--r-m); display: grid;
  }
  .menu button { text-align: left; padding: var(--s2) var(--s3); border: 0; background: none; border-radius: var(--r-s); }
  .menu button:hover { background: var(--hover); }
  .menu p { padding: var(--s2) var(--s3); font-size: var(--f-xs); }
  @media (max-width: 760px) {
    .mute { flex: 1 1 0; min-width: 0; display: flex; justify-content: flex-end; }   /* тісно — вкорочується підпис, а не ламається рядок */
    .mute .pill { min-width: 0; }
    .mute .pill span { overflow: hidden; text-overflow: ellipsis; }
    .menu { width: min(260px, calc(100vw - 2 * var(--s3))); }
    :global(.bar) .pill { padding: 0 var(--s3); min-height: 40px; white-space: nowrap; }
  }
</style>
