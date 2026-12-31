<script lang="ts">
  // Власне меню правої кнопки (AH-250). Де Mozok нічого не може зробити з елементом — меню немає зовсім.
  import { tick } from "svelte";
  import { t } from "$lib/i18n.svelte";
  import { itemsFor, MenuError, type MenuItem } from "$lib/menu";
  import { inShell } from "$lib/shell.svelte";

  let items = $state<MenuItem[]>([]);
  let pos = $state({ x: 0, y: 0 });
  let failed = $state("");
  let box = $state<HTMLDivElement | null>(null);
  let back: HTMLElement | null = null;
  let timer = 0;

  const close = () => { items = []; };
  const refocus = () => back?.focus?.({ preventScroll: true });   // без прокрутки: поле могло лишитись далеко за краєм

  async function open(e: MouseEvent) {
    if (!inShell) return;                      // у браузері меню належить браузеру
    e.preventDefault();
    const target = e.target instanceof Element ? e.target : null;
    if (target && box?.contains(target)) return;
    back = document.activeElement as HTMLElement | null;
    failed = "";
    items = target ? itemsFor(target) : [];
    if (!items.length) return;
    pos = { x: e.clientX, y: e.clientY };
    await tick();
    if (!box) return;
    // offsetWidth/Height не залежать від анімації появи (вона масштабує блок)
    pos = { x: Math.max(4, Math.min(e.clientX, innerWidth - box.offsetWidth - 4)), y: Math.max(4, Math.min(e.clientY, innerHeight - box.offsetHeight - 4)) };
    if (e.button !== 2) box.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();   // відкрито з клавіатури
  }

  async function pick(item: MenuItem) {
    if (item.disabled) return;
    close();
    refocus();
    try {
      await item.run();
    } catch (e) {
      // Буфер обміну може відмовити (заборона в системі, порожньо, не той вміст) — мовчки це виглядало б як поломка.
      failed = e instanceof MenuError ? t(e.message) : t("Не вдалося: буфер обміну недоступний.");
      clearTimeout(timer);
      timer = window.setTimeout(() => (failed = ""), 4000);
    }
  }

  function key(e: KeyboardEvent) {
    if (!items.length || !box) return;
    const all = [...box.querySelectorAll<HTMLButtonElement>("button:not(:disabled)")];
    const i = all.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "Escape") { close(); refocus(); }
    else if (e.key === "ArrowDown") all[(i + 1) % all.length]?.focus();
    else if (e.key === "ArrowUp") (i < 0 ? all.at(-1) : all[(i - 1 + all.length) % all.length])?.focus();
    else if (e.key === "Home") all[0]?.focus();
    else if (e.key === "End") all.at(-1)?.focus();
    else if ((e.key === "Enter" || e.key === " ") && i >= 0) return;          // обраний пункт натисне сам
    else if (["Shift", "Control", "Alt", "Meta"].includes(e.key)) return;
    else {
      // Будь-яка інша клавіша призначена сторінці, але меню вже описує минулий стан (виділення, поле): закриваємо
      // й клавішу не пропускаємо — інакше Enter під відкритим меню надіслав би повідомлення.
      close();
      refocus();
    }
    e.preventDefault();
    e.stopImmediatePropagation();
  }

  function away(e: Event) {
    if (items.length && !(e.target instanceof Node && box?.contains(e.target))) close();
  }
</script>

<svelte:window oncontextmenu={open} onkeydowncapture={key} onpointerdowncapture={away} onwheelcapture={away} onblur={close} onresize={close} />

{#if items.length}
  <div class="menu glass-3" role="menu" aria-label={t("Дії")} tabindex="-1" bind:this={box} style:left="{pos.x}px" style:top="{pos.y}px">
    {#each items as item, i (i)}
      <!-- mousedown не забирає фокус і виділення з поля, над яким відкрито меню -->
      <button type="button" role="menuitem" disabled={item.disabled} onmousedown={(e) => e.preventDefault()} onclick={() => pick(item)}>{t(item.label)}</button>
    {/each}
  </div>
{:else if failed}
  <div class="menu note glass-3" role="status" style:left="{pos.x}px" style:top="{pos.y}px">{failed}</div>
{/if}

<style>
  .menu {
    position: fixed; z-index: 100; min-width: 168px; max-width: 280px; padding: var(--s1);
    border-radius: var(--r-s); display: grid; box-shadow: var(--shadow-l);
    animation: pop var(--t-fast) var(--ease);
  }
  .note { padding: var(--s2) var(--s3); color: var(--muted); pointer-events: none; }
  button {
    all: unset; box-sizing: border-box; padding: 6px var(--s3); border-radius: 8px; font-size: var(--f-s);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: default;
  }
  button:hover:not(:disabled), button:focus-visible { background: var(--hover); outline: none; }
  button:disabled { color: var(--faint); }
  @keyframes pop { from { opacity: 0; transform: scale(0.97); } }
  @media (prefers-reduced-motion: reduce) { .menu { animation: none; } }
</style>
