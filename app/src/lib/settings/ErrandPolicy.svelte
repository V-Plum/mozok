<script module lang="ts">
  // «Дозволи доручень» (AH-295): чи діє дозвіл, даний у розмові доручення, в усіх його запусках. null — ядро старіше або доступу немає.
  let errandPolicy = $state<"errand" | "run" | null>(null);
  let policyBusy = $state(false);
</script>

<script lang="ts">
  import { core, errandsGet, errandsPost, why } from "$lib/core.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  async function setErrandPolicy(v: "errand" | "run") {
    if (v === errandPolicy) return;
    policyBusy = true;
    try {
      errandPolicy = (await errandsPost({ policy: v })).allow_policy ?? v;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      policyBusy = false;
    }
  }
  $effect(() => {
    void lang();
    if (core.online) errandsGet().then((e) => (errandPolicy = e.allow_policy ?? null)).catch(() => {});
  });
</script>

{#if errandPolicy !== null}
  <article class="card glass-2 rise form" style:--i={1}>
    <h3>{t("Дозволи доручень")}</h3>
    <div class="field"><span>{t("«Завжди дозволяти» в розмові доручення діє")}</span>
      <Seg value={errandPolicy} label={t("«Завжди дозволяти» в розмові доручення діє")} onchange={setErrandPolicy} disabled={policyBusy}
           options={[["errand", t("У всіх запусках доручення")], ["run", t("Лише в цьому запуску")]]} />
    </div>
    <p class="muted">{errandPolicy === "errand"
      ? t("Дозвіл, який ви дали в розмові доручення, запам'ятовується в самому дорученні: наступні запуски за розкладом про це не питають. Для командного рядка це дозвіл на саму команду, а не на будь-яку. Дозволи видно на картці доручення, там же їх можна зняти; зміна задачі чи теки доручення скидає їх. Перемикання на «Лише в цьому запуску» теж скидає всі запам'ятані дозволи.")
      : t("Кожен запуск доручення починає без дозволів: агент чекатиме на вас щоразу, коли йому потрібна команда чи правка.")}</p>
    <p class="muted">{t("Дозволи на дії самого Mozok — на картці «Дозволи агентам».")}</p>
  </article>
{/if}

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .form { padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
  }
</style>
