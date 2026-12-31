<script lang="ts">
  // Вартовий безпеки дому (AH-204): нові пристрої, відкриті порти, вхід у Home Assistant. Лише показує.
  import { onMount } from "svelte";
  import { core, isWeb, security, securityKnown, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { SecurityInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  let info = $state<SecurityInfo | null>(null);
  let busy = $state<Record<string, boolean>>({});
  let quiet = $state(false); // рядки «усе гаразд» згорнуто
  const canAct = $derived(!isWeb || !!core.web.can_act);
  const shown = $derived((info?.findings ?? []).filter((f) => quiet || f.state !== "ok"));
  const calm = $derived((info?.findings ?? []).filter((f) => f.state === "ok").length);

  async function load() {
    try {
      info = await security();
    } catch {
      /* ядро старішої версії або не відповідає: картки просто немає */
    }
  }
  async function know(device: string) {
    busy[device] = true;
    try {
      info = await securityKnown(device);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy[device] = false;
    }
  }
  onMount(() => {
    load();
    const id = setInterval(load, 60000);
    return () => clearInterval(id);
  });
</script>

{#if info && (info.findings.length || info.gaps.length)}
  <article class="card glass-2 rise">
    <h3>{t("Безпека дому")}</h3>
    {#if !shown.length}<p class="muted">{t("Зауважень немає.")}</p>{/if}
    <ul>
      {#each shown as f (f.id)}
        <li><div class="row"><Dot state={f.state === "warn" ? "warn" : f.state === "ok" ? "ok" : "unknown"} size="s" />
            <div class="it"><span class="selectable">{f.title}</span>{#if f.detail}<span class="muted selectable">{f.detail}</span>{/if}</div>
            {#if f.device && canAct}<Button busy={busy[f.device]} onclick={() => know(f.device!)}>{t("Знаю цей пристрій")}</Button>{/if}
          </div></li>
      {/each}
    </ul>
    {#if info.new > 1 && canAct}<div class="tail"><Button kind="ghost" busy={busy.all} onclick={() => know("all")}>{t("Знаю всі ({n})", { n: info.new })}</Button></div>{/if}
    {#if info.new}<p class="muted note">{t("Mozok нічого не блокує: незнайомий пристрій вимикають у роутері. Непозначений пристрій за {n} днів стає знайомим сам.", { n: info.settle_days })}</p>{/if}
    {#each info.gaps as g}<p class="muted note selectable">{g.title}</p>{/each}
    {#if calm}<button class="more" aria-expanded={quiet} onclick={() => (quiet = !quiet)}>{quiet ? t("Сховати перевірене") : t("Перевірено без зауважень: {n}", { n: calm })}</button>{/if}
  </article>
{/if}

<style>
  .card { display: grid; gap: var(--s3); padding: var(--s5); border-radius: var(--r-l); }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  .row { display: flex; align-items: baseline; gap: var(--s3); }
  .it { flex: 1; display: grid; min-width: 0; gap: 1px; }
  .it > * { overflow-wrap: anywhere; }
  .it > :not(:first-child) { font-size: var(--f-xs); }
  p { margin: 0; }
  .note { font-size: var(--f-xs); }
  .tail { display: flex; justify-content: flex-end; }
  .more { justify-self: start; min-height: 32px; padding: var(--s1) var(--s3); margin-left: calc(-1 * var(--s3)); border: 0; border-radius: 999px; background: none; color: var(--muted); font: inherit; font-size: var(--f-xs); }
  .more:hover { background: var(--hover); color: var(--text); }
  @media (max-width: 760px) { .row { flex-wrap: wrap; justify-content: flex-end; } .row .it { flex: 1 1 calc(100% - 40px); } }
</style>
