<script lang="ts">
  // Перший крок майстра: Claude Code або Codex (AH-190). Встановлює й входить людина, у видимому терміналі.
  import { t } from "$lib/i18n.svelte";
  import { cli } from "$lib/chat/names";
  import type { SetupStep } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  let { s, busy, onterminal }: { s: SetupStep; busy: boolean; onterminal: (what: string) => void } = $props();
  const done = $derived(s.state === "done");
  const lead = $derived(done ? "" : s.codex?.installed && !s.installed ? "codex" : "claude");   // одна головна кнопка: ближча до готовності
  const rows = $derived([
    { id: "claude", has: !!s.installed, signed: !!s.signed_in, plan: t("підписка Claude"), note: "", checking: false },
    { id: "codex", has: !!s.codex?.installed, signed: !!s.codex?.signed_in, plan: t("підписка ChatGPT"), note: s.codex?.note ?? "", checking: !!s.codex?.checking },
  ]);
</script>

{#if done}
  <p class="muted">{t("Агент питає вашої згоди перед кожною зміною.")}</p>
{:else}
  <p>{t("Досить одного з двох. Mozok відкриє термінал з офіційною командою, а у свій обліковий запис ви ввійдете самі.")}</p>
  {#if s.by_link}<p class="muted">{t("Для входу термінал покаже посилання: натисніть або скопіюйте його й увійдіть у своєму браузері. Claude Code дасть код, який треба вставити в термінал; Codex — код, який треба ввести на сторінці.")}</p>{/if}
{/if}
<ul>
  {#each rows as r (r.id)}
    {#if !done || r.has}
      <li>
        <span class="who"><b>{cli(r.id)}</b> <span class="muted">{r.signed ? t("готовий") : r.checking ? t("перевіряю…") : r.has ? t("лишилось увійти") : r.plan}</span>
          {#if r.has && !r.signed && r.note}<span class="muted why">{r.note}</span>{/if}</span>
        {#if !r.signed && !r.checking}
          <Button kind={r.id === lead ? "accent" : "plain"} {busy} onclick={() => onterminal(`${r.id}_${r.has ? "login" : "install"}`)}>{r.has ? t("Увійти") : t("Встановити")}</Button>
        {/if}
      </li>
    {/if}
  {/each}
</ul>

<style>
  ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
  li { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .who { min-width: 0; }
  .why { display: block; font-size: 0.92em; }
</style>
