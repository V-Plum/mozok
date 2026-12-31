<script lang="ts">
  // Повідомлення в кутку: підсумки дій і хід голосового звернення.
  import { fly } from "svelte/transition";
  import { t } from "$lib/i18n.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import { stopAudio, voice } from "$lib/voice.svelte";
  import { drop, toasts } from "./toast.svelte";

  // Смужка голосу: видно, поки триває звернення, і ще трохи після відповіді.
  let voiceTick = $state(0);
  const voiceShown = $derived(voice.at > 0 && (voice.phase !== "idle" || voiceTick < voice.at + (voice.error ? 9000 : 6000)));
  $effect(() => {
    voiceTick = voice.at;
    if (voice.phase !== "idle") return;
    const timer = setTimeout(() => (voiceTick = Date.now()), voice.error ? 9100 : 6100);
    return () => clearTimeout(timer);
  });
</script>

<div class="toasts" aria-live="polite">
  {#if voiceShown}
    <div class="toast glass-3 voice" transition:fly={{ y: 8, duration: 180 }}>
      <Dot state={voice.error ? "warn" : voice.phase === "idle" ? "ok" : "unknown"} size="s" />
      <span class="selectable">
        {#if voice.error}{voice.error}
        {:else if voice.phase === "listening"}{t("Слухаю…")}
        {:else}
          {#if voice.heard}<span class="muted block">«{voice.heard}»</span>{/if}
          {voice.phase === "thinking" ? (voice.queued ? t("Агент ще зайнятий, звернення в черзі…") : t("Думаю…")) : voice.reply}
        {/if}
      </span>
      {#if voice.phase === "speaking"}<button class="x" aria-label={t("Зупинити")} onclick={stopAudio}>×</button>{/if}
    </div>
  {/if}
  {#each toasts.list as note (note.id)}
    <div class="toast glass-3" transition:fly={{ y: 8, duration: 180 }}>
      <Dot state={note.ok ? "ok" : "warn"} size="s" />
      <span class="selectable">{note.text}</span>
      {#if !note.ok}
        <button class="x" aria-label={t("Закрити")} onclick={() => drop(note.id)}>×</button>
      {/if}
    </div>
  {/each}
</div>

<style>
  .toasts { position: fixed; right: var(--s5); bottom: var(--s5); display: grid; gap: var(--s2); z-index: 36; max-width: 420px; }
  .toast { display: flex; align-items: center; gap: var(--s3); padding: var(--s3) var(--s4); border-radius: var(--r-m); }
  .x { border: 0; background: none; color: var(--muted); font-size: 16px; padding: 0 var(--s1); }
  .voice .block { display: block; font-size: var(--f-xs); }
  @media (max-width: 760px) {
    .toasts { left: var(--s3); right: var(--s3); bottom: calc(80px + env(safe-area-inset-bottom)); max-width: none; }
  }
</style>
