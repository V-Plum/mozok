<script lang="ts">
  // Вихід з Mozok (AH-177): зупиняється все — ядро, вартовий, завдання, агенти. Тому лише з трея й лише
  // після цього вікна, де наслідки названо прямо й видно, що саме зараз працює.
  import { onDestroy } from "svelte";
  import { fade, scale } from "svelte/transition";
  import { activity, shutdownCore } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { ActivityInfo } from "$lib/types";
  import Button from "./Button.svelte";
  import { modal, trap } from "./modal";

  let { oncancel }: { oncancel: () => void } = $props();

  let busy = $state<ActivityInfo["busy"]>([]);
  let known = $state(false); // чи вдалося спитати ядро, що працює
  let waiting = $state(false); // «Вийти, коли закінчать»
  let leaving = $state(false);

  const KIND: Record<string, () => string> = {
    chat: () => t("розмова з агентом"),
    terminal: () => t("агент у терміналі"),
    job: () => t("завдання"),
    run: () => t("оновлення або перезапуск"),
    backup: () => t("бекап"),
    action: () => t("дія"),
  };

  async function look() {
    try {
      busy = (await activity()).busy;
      known = true;
    } catch {
      known = false; // ядро не відповідає — виходити однаково можна
      busy = [];
    }
    if (waiting && known && !busy.length) leave();
  }
  look();
  const timer = setInterval(look, 3000);
  onDestroy(() => clearInterval(timer));

  async function leave() {
    if (leaving) return;
    leaving = true;
    clearInterval(timer);
    // Ядро завершується саме й каже Home Assistant, що його вимкнули навмисно; решту закриває оболонка.
    await shutdownCore(true).catch(() => {});
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("quit_all");
  }

  function key(e: KeyboardEvent) {
    if (e.key === "Escape" && !leaving) oncancel();
  }
</script>

<svelte:window onkeydown={key} />

<div class="scrim" transition:fade={{ duration: 140 }} onclick={() => !leaving && oncancel()} role="presentation"></div>
<div class="wrap">
  <div class="dialog glass-3" role="alertdialog" aria-modal="true" aria-labelledby="quit-title" tabindex="-1" {@attach modal} onkeydown={trap}
       transition:scale={{ duration: 180, start: 0.96 }}>
    <h2 id="quit-title">{t("Вийти з Mozok?")}</h2>
    <p class="warn">{t("Дім лишиться без нагляду, доки ви не запустите Mozok знову.")}</p>
    <ul class="loss">
      <li>{t("вартовий не перевірятиме дім і не надсилатиме сповіщень")}</li>
      <li>{t("бекапи та інші завдання за розкладом не запускатимуться")}</li>
      <li>{t("автоматичні відновлення з плагінів не спрацюють")}</li>
      <li>{t("Помічник і всі агенти зупиняться; розмови й вкладки відновляться після запуску")}</li>
      <li>{t("колектор поведінки не записуватиме події")}</li>
    </ul>
    {#if busy.length}
      <div class="busy">
        <b>{t("Зараз працює: {n}", { n: busy.length })}</b>
        <ul>
          {#each busy.slice(0, 6) as b, i (i)}
            <li><span class="muted">{KIND[b.kind]?.() ?? b.kind}</span> · {b.title}</li>
          {/each}
          {#if busy.length > 6}<li class="muted">{t("…і ще {n}", { n: busy.length - 6 })}</li>{/if}
        </ul>
        <span class="muted">{t("Якщо вийти зараз, ці роботи обірвуться посередині.")}</span>
      </div>
    {/if}
    <p class="muted hint">{t("Щоб система просто помовчала, є «Призупинити на годину» в меню значка — пауза сама закінчиться.")}</p>
    <div class="row">
      <Button onclick={oncancel} disabled={leaving}>{t("Скасувати")}</Button>
      <span class="grow"></span>
      {#if busy.length}
        <Button disabled={leaving} onclick={() => (waiting = !waiting)}>
          {waiting ? t("Чекаю, поки закінчать… (скасувати)") : t("Вийти, коли закінчать")}
        </Button>
      {/if}
      <Button kind="danger" busy={leaving} onclick={leave}>{t("Вийти зараз")}</Button>
    </div>
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; background: rgb(0 0 0 / 0.5); z-index: 60; }
  .wrap { position: fixed; inset: 0; display: grid; place-items: center; z-index: 61; pointer-events: none; padding: var(--s4); }
  .dialog { pointer-events: auto; width: min(520px, 100%); border-radius: var(--r-l); padding: var(--s5); display: grid; gap: var(--s3); }
  h2 { margin: 0; font-size: var(--f-l); }
  p { margin: 0; }
  .warn { font-weight: 600; color: var(--crit); }
  ul { margin: 0; padding-left: 1.2em; display: grid; gap: 4px; }
  .loss { font-size: var(--f-s); }
  .busy { display: grid; gap: 6px; padding: var(--s3); border-radius: var(--r-s); background: color-mix(in oklch, var(--warn) 12%, transparent); box-shadow: inset 0 0 0 1px color-mix(in oklch, var(--warn) 40%, transparent); font-size: var(--f-s); }
  .busy .muted, .hint { font-size: var(--f-xs); }
  .row { display: flex; gap: var(--s2); align-items: center; margin-top: var(--s2); flex-wrap: wrap; }
  .grow { flex: 1; }
</style>
