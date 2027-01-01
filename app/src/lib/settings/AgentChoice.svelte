<script lang="ts">
  // Хто відповідає, коли агента не названо (AH-345): «запитати про це», розбір оновлення, голос, нова розмова. Один агент — вибирати нема з чого.
  import { call, chats, core, isWeb, why } from "$lib/core.svelte";
  import { cli } from "$lib/chat/names";
  import { t } from "$lib/i18n.svelte";
  import type { AgentChoiceInfo } from "$lib/settings/choice";
  import type { ChatsInfo } from "$lib/types";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  let info = $state<AgentChoiceInfo | null>(null);
  let busy = $state(false);
  const full = $derived(!isWeb || core.web.level === "full");

  $effect(() => {
    if (core.online && full) chats().then((v) => (info = v.choice ?? null)).catch(() => {});
  });
  async function set(v: string) {
    if (v === info?.wanted) return;
    busy = true;
    try {
      info = (await call<ChatsInfo>("/api/v1/chats/provider", { provider: v })).choice ?? null;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
</script>

{#if info && full && (info.installed.length > 1 || (info.wanted && !info.installed.includes(info.wanted)))}
  <article class="card glass-2 rise">
    <h3>{t("Хто відповідає")}</h3>
    <div class="field"><span>{t("Агент для нових розмов")}</span>
      <Seg value={info.wanted} label={t("Агент для нових розмов")} onchange={set} disabled={busy}
           options={[["", t("Вибирає Mozok")], ...(info.installed.map((p) => [p, cli(p)] as const))]} />
    </div>
    <p class="muted">{t("Цей агент відповідає на «Спитати агента», розбирає оновлення, веде голосову розмову й пропонується в нових розмовах і дорученнях. Розмов і доручень, які вже є, вибір не змінює; голосом інший агент почне нову розмову.")}
      {#if info.wanted && !info.installed.includes(info.wanted)}{t("{cli} на цьому комп'ютері вже немає, тож відповідає {other}.", { cli: cli(info.wanted), other: cli(info.now) })}{:else if !info.wanted}{t("Зараз це {cli}.", { cli: cli(info.now) })}{/if}</p>
  </article>
{/if}

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  @media (max-width: 760px) { .field { flex-wrap: wrap; } }
</style>
