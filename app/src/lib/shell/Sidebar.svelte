<script lang="ts">
  // Меню розділів: бічна панель; на вузькому екрані — нижня.
  import { t } from "$lib/i18n.svelte";
  import { phone } from "$lib/phone.svelte";
  import type { Health } from "$lib/types";
  import Dot from "$lib/ui/Dot.svelte";
  import Icon from "$lib/ui/Icon.svelte";
  import type { Badge } from "./badges";
  import type { Section } from "./pages";

  let { page = $bindable(), slim = $bindable(), more = $bindable(), overall, mainPages, restPages, marks, restMark, onpalette }: {
    page: Section["id"]; slim: boolean; more: boolean; overall: Health; mainPages: Section[]; restPages: Section[];
    marks: Record<string, Badge | null>; restMark: Badge | null; onpalette: () => void;
  } = $props();
</script>

<nav class={["glass-2", { slim }]}>
  <div class="brand">
    <Dot state={overall} />
    <span>Mozok</span>
    <button class="fold" onclick={() => (slim = !slim)} title={slim ? t("Розгорнути панель") : t("Згорнути панель")} aria-label={slim ? t("Розгорнути панель") : t("Згорнути панель")} aria-expanded={!slim}>
      <span class={["chev", { back: !slim }]}><Icon name="chevron" size={16} /></span>
    </button>
  </div>
  {#if !phone.current}
    <button class="nav find" onclick={onpalette} title={t("Знайти розділ, дію чи розмову (Ctrl+K)")} aria-haspopup="dialog" aria-keyshortcuts="Control+K">
      <Icon name="search" /><span>{t("Знайти")}</span><kbd>Ctrl K</kbd>
    </button>
  {/if}
  {#each mainPages as p (p.id)}
    <button class={["nav", { active: page === p.id }]} aria-current={page === p.id ? "page" : undefined} onclick={() => (page = p.id)} title={p.title()} aria-label={marks[p.id] ? `${p.title()}: ${marks[p.id]!.title}` : undefined}>
      <Icon name={p.id} />
      <span>{p.title()}</span>
      {#if marks[p.id]}<i class={["count", "num", marks[p.id]!.level]} title={marks[p.id]!.title} aria-hidden="true">{marks[p.id]!.n > 99 ? "99+" : marks[p.id]!.n}</i>{/if}
    </button>
  {/each}
  {#if restPages.length}
    <button class={["nav", { active: restPages.some((p) => p.id === page) }]} aria-current={restPages.some((p) => p.id === page) ? "true" : undefined} onclick={() => (more = true)} aria-haspopup="dialog" aria-expanded={more} aria-label={restMark ? `${t("Ще")}: ${restMark.title}` : undefined}>
      <Icon name="more" />
      <span>{t("Ще")}</span>
      {#if restMark}<i class={["count", "num", restMark.level]} title={restMark.title} aria-hidden="true">{restMark.n > 99 ? "99+" : restMark.n}</i>{/if}
    </button>
  {/if}
  <div class="grow"></div>
</nav>

<style>
  .grow { flex: 1; }
  /* Навігація — окрема скляна панель, що «плаває» над тлом */
  nav { display: flex; flex-direction: column; gap: var(--s1); padding: var(--s3); margin: var(--s3) 0 var(--s3) var(--s3); border-radius: var(--r-l); min-height: 0; overflow-y: auto; }
  .slim .brand { flex-direction: column; gap: var(--s2); padding: var(--s2) 0 var(--s3); }
  .slim .brand > span, .slim .nav > span { display: none; }
  .slim .nav { justify-content: center; padding-left: 0; padding-right: 0; }
  .fold { margin-left: auto; border: 0; background: none; color: var(--faint); width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center; transition: background var(--t-fast), color var(--t-fast); }
  .slim .fold { margin-left: 0; }
  .fold:hover { background: var(--hover); color: var(--text); }
  .fold .chev { display: grid; transition: transform 220ms var(--ease); }
  .fold .chev.back { transform: rotate(180deg); }
  .brand { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s3) var(--s4); font-weight: 600; font-size: var(--f-m); }
  .nav {
    display: flex; align-items: center; gap: var(--s3); padding: var(--s2) var(--s3); min-height: 38px; border: 0;
    border-radius: 999px; background: none; color: var(--muted); text-align: left;
    transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .nav:hover { background: var(--hover); color: var(--text); }
  .count { margin-left: auto; font-style: normal; font-size: 11px; font-weight: 700; padding: 0 7px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }
  .count.warn { background: var(--warn); color: #1b1300; }
  .count.crit { background: oklch(0.55 0.2 22); color: #fff; } /* сталий темніший червоний: білі цифри читаються в обох темах */
  .nav.active .count.info { background: var(--on-accent); color: var(--accent); }
  .nav.active .count.warn, .nav.active .count.crit { box-shadow: 0 0 0 1.5px rgb(255 255 255 / 0.7); }
  .slim .nav { position: relative; }
  .slim .count { position: absolute; top: 2px; right: 8px; padding: 0 5px; }
  .nav.active { background: var(--accent); color: var(--on-accent); font-weight: 600; box-shadow: 0 6px 18px oklch(0.7 0.13 var(--hue) / 0.28); }
  .chev { color: var(--faint); transition: transform var(--t-fast) var(--ease); }
  .nav kbd { margin-left: auto; font: inherit; font-size: var(--f-xs); color: var(--faint); }
  .slim .nav kbd { display: none; }
  @media (max-width: 760px) {
    .fold { display: none; }
    nav {
      order: 2; flex-direction: row; justify-content: space-between; gap: 0; overflow: visible;
      margin: 0 var(--s2) calc(var(--s2) + env(safe-area-inset-bottom)); padding: var(--s1);
    }
    .brand, nav .grow { display: none; }
    /* не більше п'яти кнопок (AH-213): значок, підпис під ним і число на бейджі */
    .nav, .slim .nav { flex: 1 1 0; min-width: 0; flex-direction: column; justify-content: center; gap: 2px; min-height: 52px; padding: 0 2px; border-radius: var(--r-m); position: relative; }
    .nav span, .slim .nav > span { display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; line-height: 1.2; }
    .nav .count, .slim .nav .count { position: absolute; top: 3px; right: auto; left: calc(50% + 6px); margin: 0; padding: 0 5px; font-size: 10px; line-height: 15px; }
    .nav .count.info { background: var(--accent); color: var(--on-accent); }
    .nav.active .count.info { background: var(--on-accent); color: var(--accent); }
  }
</style>
