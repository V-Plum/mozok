<script lang="ts">
  // «Друга думка» (AH-236): коли інший агент перевіряє запит, перш ніж власник вирішить.
  import { core, isWeb, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { opinionInfo, opinionSet, type OpinionMode } from "$lib/approvals/opinion";
  import { opinionKnown } from "$lib/approvals/SecondOpinion.svelte";
  import { cli } from "$lib/chat/names";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  let info = $state<Awaited<ReturnType<typeof opinionInfo>>>(null);
  let busy = $state(false);
  const full = $derived(!isWeb || core.web.level === "full");

  $effect(() => {
    if (core.online && full) opinionInfo().then((v) => (info = v)).catch(() => {});
  });
  async function set(v: OpinionMode) {
    if (v === info?.mode) return;
    busy = true;
    try {
      info = await opinionSet(v);
      opinionKnown(info);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
</script>

{#if info?.available && full}
  <article class="card glass-2 rise">
    <h3>{t("Друга думка")}</h3>
    <div class="field"><span>{t("Запит агента перевіряє інший агент")}</span>
      <Seg value={info.mode} label={t("Запит агента перевіряє інший агент")} onchange={set} disabled={busy}
           options={[["auto", t("Кожен запит")], ["ask", t("Лише кнопкою")], ["off", t("Ніколи")]]} />
    </div>
    <p class="muted">{t("Перш ніж ви вирішите, другий агент ({cli}; іншої моделі, якщо просить він сам і відомо якою) читає дію, її наслідки й останні слова з розмови та пише, що йому не подобається. Зробити він нічого не може й нічого не вирішує: дозволяєте лише ви, і чекати на нього не треба. Кожна думка — короткий запуск {cli} у межах вашої підписки, тому типово її питає лише кнопка на запиті. «Кожен запит» питає сам про дії Mozok, не більше 30 разів на годину; про команди, правки файлів і плани в розмовах думку завжди питає кнопка, вона є і в Telegram. Туди думка приходить текстом, лише коли ні в запиті, ні в розмові, ні в самій думці нічого не схоже на пароль. На запиті дії Mozok показано ще й слова агента, що просить.", { cli: cli(info.by) })}</p>
  </article>
{/if}

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  @media (max-width: 760px) { .field { flex-wrap: wrap; } }
</style>
