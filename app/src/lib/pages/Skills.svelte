<script lang="ts">
  // Налаштування → скіли для агентів (AH-184): знання, з якими агенти Mozok працюють у домі.
  import { onMount } from "svelte";
  import { agentSkills, remote, setAgentSkills, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { AgentSkills } from "$lib/types";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<AgentSkills | null>(null);

  onMount(async () => {
    try {
      info = await agentSkills();
    } catch {
      info = null;
    }
  });
  async function set(on: boolean) {
    try {
      info = await setAgentSkills(on);
      toast(true, on ? t("Скіли увімкнено. Нові розмови з агентами отримають їх одразу.") : t("Скіли вимкнено. Діє для нових розмов."));
    } catch (e) {
      toast(false, why(e, t("Не вдалося змінити: ядро не відповіло.")));
    }
  }
</script>

{#if info}
  <article class="card glass-2 rise form" style:--i={4}>
    <h3>{t("Скіли для агентів")}</h3>
    <p class="muted">{t("Готові знання про Home Assistant, автоматизації й Mozok. Агент читає потрібне, коли береться за справу.")}</p>
    {#if !remote()}
      <div class="field"><span>{t("Давати скіли агентам")}</span>
        <Seg value={info.enabled} label={t("Давати скіли агентам")} options={[[true, t("Так")], [false, t("Ні")]]} onchange={(v: boolean) => set(v)} />
      </div>
    {/if}
    <ul class={{ off: !info.enabled }}>
      {#each info.skills as s (s.id)}
        <li>
          <span class="name">{s.title}{#if s.own}<span class="muted"> · {s.replaces ? t("ваш, замість вбудованого") : t("ваш")}</span>{/if}</span>
          <span class="muted">{s.error ? t("Не завантажився: {e}", { e: s.error }) : s.summary}</span>
        </li>
      {/each}
    </ul>
    {#if !remote()}
      <p class="muted">{t("Власні скіли кладіть сюди, оновлення Mozok їх не чіпає:")} <span class="path">{info.folder}</span></p>
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  ul.off { opacity: 0.55; }
  li { display: grid; gap: 2px; }
  li .muted { font-size: var(--f-s); }
  .path { user-select: text; -webkit-user-select: text; overflow-wrap: anywhere; }
</style>
