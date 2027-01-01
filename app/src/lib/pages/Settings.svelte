<script lang="ts">
  // Налаштування: вкладки з картками; кожна картка — у своєму файлі, розкладка — settings/places.svelte.ts (AH-357).
  // Усі вкладки живуть водночас, видно одну: недописане у формі не губиться, коли зазирнули в сусідню.
  import { untrack } from "svelte";
  import { core } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import About from "$lib/settings/About.svelte";
  import Advanced from "$lib/settings/Advanced.svelte";
  import Alerts from "$lib/settings/Alerts.svelte";
  import ErrandPolicy from "$lib/settings/ErrandPolicy.svelte";
  import AgentChoice from "$lib/settings/AgentChoice.svelte";
  import { cardsOf, place, shown, TABS, TAB_TITLE, type Card } from "$lib/settings/places.svelte";
  import OpinionMode from "$lib/settings/OpinionMode.svelte";
  import Guide from "$lib/settings/Guide.svelte";
  import Look from "$lib/settings/Look.svelte";
  import Startup from "$lib/settings/Startup.svelte";
  import AdaptCard from "./Adapt.svelte";
  import AgentLinks from "./AgentLinks.svelte";
  import AgentRules from "./AgentRules.svelte";
  import HomeLink from "./HomeLink.svelte";
  import NetAccess from "./NetAccess.svelte";
  import Plugins from "./Plugins.svelte";
  import Profile from "./Profile.svelte";
  import Protect from "./Protect.svelte";
  import PushCard from "./PushCard.svelte";
  import RouterLink from "./RouterLink.svelte";
  import Skills from "./Skills.svelte";
  import ThisDevice from "./ThisDevice.svelte";
  import TgApprove from "./TgApprove.svelte";
  import VoiceCard from "./VoiceCard.svelte";

  let { toast, onrequest, onwizard, ontour }: {
    toast: (ok: boolean, text: string) => void; onrequest: (id: string) => void; onwizard: () => void; ontour: () => void;
  } = $props();

  let root = $state<HTMLElement>();
  const cardAt = (c: Card) => root?.querySelector<HTMLElement>(`[data-card="${c}"] > *`) ?? null;

  // Картки ховаються самі (немає прав, ядро старіше), тож порожню вкладку видно лише з того, що намальовано.
  // Поява картки видна одразу, а відсутність — лише за 1,5 с і з живим ядром: інакше вкладки блимали б щоразу.
  let settled = $state(false);
  $effect(() => {
    if (!root) return;
    const sure = settled && core.online;
    const look = () => {
      const was = untrack(() => place.absent);
      const now = TABS.flatMap(cardsOf).filter((c) => !cardAt(c) && (sure || was.includes(c)));
      if (now.join() !== was.join()) place.absent = now;
    };
    look();
    const eye = new MutationObserver(look);
    eye.observe(root, { childList: true, subtree: true });
    return () => eye.disconnect();
  });
  $effect(() => {
    if (!core.online) return;
    const wait = setTimeout(() => (settled = true), 1500);
    return () => { clearTimeout(wait); settled = false; };
  });

  // Картки читають дані один раз. Ті, що не дочекались ядра, починають знову, щойно воно відповіло; намальовані не чіпаємо: там може бути чернетка.
  let again = $state<Partial<Record<Card, number>>>({});
  let lost = false;
  $effect(() => {
    if (!core.online) { lost = true; return; }
    if (!lost) return;
    lost = false;
    untrack(() => TABS.flatMap(cardsOf).filter((c) => !cardAt(c)).forEach((c) => (again[c] = (again[c] ?? 0) + 1)));
  });

  // Інша вкладка відкривається згори, а не на місці, докуди прокрутили попередню.
  let seen = shown();
  $effect(() => {
    const now = shown();
    if (now === seen) return;
    seen = now;
    if (!untrack(() => place.card)) root?.closest("section")?.scrollTo({ top: 0 });
  });

  // Перехід до картки: чекаємо, доки вона намалюється, і тримаємо її вгорі, поки довантажуються сусідні. Рух людини це спиняє.
  $effect(() => {
    const want = place.card;
    if (!want || !root) return;
    const go = () => cardAt(want)?.scrollIntoView({ block: "start" });
    const eye = new MutationObserver(go);
    const stop = () => { eye.disconnect(); clearTimeout(end); acts.forEach((a) => window.removeEventListener(a, stop, true)); if (place.card === want) place.card = null; };
    const acts = ["wheel", "touchstart", "pointerdown", "keydown"];
    const end = setTimeout(stop, 2500);
    acts.forEach((a) => window.addEventListener(a, stop, { capture: true, passive: true }));
    eye.observe(root, { childList: true, subtree: true });
    requestAnimationFrame(go);
    return stop;
  });
</script>

{#snippet card(id: Card)}
  {#if id === "look"}<Look />
  {:else if id === "guide"}<Guide {onwizard} {ontour} />
  {:else if id === "voice"}<VoiceCard {toast} agents={core.features?.agents !== false} />
  {:else if id === "startup"}<Startup />
  {:else if id === "profile"}<Profile {toast} />
  {:else if id === "about"}<About />
  {:else if id === "advanced"}<Advanced />
  {:else if id === "ha"}<HomeLink {toast} />
  {:else if id === "plugins"}<Plugins {toast} />
  {:else if id === "adapt"}<AdaptCard {toast} />
  {:else if id === "protect"}<Protect {toast} />
  {:else if id === "rules"}<AgentRules {toast} />
  {:else if id === "errands"}<ErrandPolicy {toast} />
  {:else if id === "telegram"}<TgApprove {toast} />
  {:else if id === "choice"}<AgentChoice {toast} />
  {:else if id === "opinion"}<OpinionMode {toast} />
  {:else if id === "skills"}<Skills {toast} />
  {:else if id === "links"}<AgentLinks {toast} />
  {:else if id === "push"}<PushCard {toast} />
  {:else if id === "notices"}<Alerts {toast} {onrequest} />
  {:else if id === "access"}<NetAccess {toast} />
  {:else if id === "device"}<ThisDevice {toast} />
  {:else if id === "router"}<RouterLink {toast} />{/if}
{/snippet}

<div class="tabs" bind:this={root}>
  {#each TABS as tab (tab)}
    <div class="tab" role="group" aria-label={TAB_TITLE[tab]()} hidden={shown() !== tab}>
      {#each cardsOf(tab) as id (id)}<div class="slot" data-card={id}>{#key again[id]}{@render card(id)}{/key}</div>{/each}
      {#if core.seen && !core.online && tab !== "general"}<p class="muted">{t("Ядро не відповіло.")}</p>{/if}
    </div>
  {/each}
</div>

<style>
  .tabs, .tab { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s4); align-content: start; }
  .tab[hidden] { display: none; }
  .slot { display: contents; }
  .slot > :global(*) { scroll-margin-top: var(--s3); }
</style>
