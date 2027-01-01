<script module lang="ts">
  import { opinionInfo } from "$lib/approvals/opinion";
  // Чи є кого питати: одне питання ядру на вікно, а не на кожну картку.
  let info = $state<Awaited<ReturnType<typeof opinionInfo>>>(null);
  export function opinionKnown(v: typeof info) { info = v; }
</script>

<script lang="ts">
  // На картці запиту: слова агента, що просить, і думка другого (AH-236). Це думка, а не дозвіл: рішення — кнопками поруч.
  // Запит на дію Mozok або дозвіл усередині розмови (AH-328): для нього id — «ask:розмова:запит».
  import { onMount } from "svelte";
  import { why } from "$lib/core.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import { opinionAsk, type Opinion } from "$lib/approvals/opinion";
  import Button from "$lib/ui/Button.svelte";

  let { id, opinion: op, toast }: { id: string; opinion?: Opinion; toast: (ok: boolean, text: string) => void } = $props();

  const STALE = 90; // с: довше другий агент не думає — ядро перезапускалось
  let busy = $state(false);
  let now = $state(Date.now() / 1000);
  const thinking = $derived(op?.state === "running" && now - op.at < STALE);
  const canAsk = $derived(!!info?.available && info.mode !== "off" && !thinking && op?.state !== "done");
  const text = $derived((lang() === "en" ? op?.en : op?.uk) ?? "");
  onMount(() => {
    opinionInfo().then((v) => (info = v)).catch(() => {});
    const timer = setInterval(() => (now = Date.now() / 1000), 5000);
    return () => clearInterval(timer);
  });

  async function ask() {
    busy = true;
    try {
      await opinionAsk(id);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
</script>

<!-- картки оголошуються вголос одразу; думка доходить згодом і читача не перебиває -->
<div aria-live="off">
{#if op?.why}<p class="line selectable"><span class="muted">{t("Агент, що просить:")}</span> {op.why}</p>{/if}
{#if thinking}
  <p class="line muted">{t("Другий агент перевіряє запит…")}</p>
{:else if op?.state === "done"}
  <p class={["line", "selectable", { warn: op.verdict !== "fine" }]}>
    <span class="muted">{op.verdict === "against" ? t("Друга думка — проти:") : op.verdict === "doubts" ? t("Друга думка — є сумніви:") : t("Друга думка — заперечень немає:")}</span> {text}</p>
{:else if op?.state === "failed"}
  <p class="line muted">{t("Друга думка не вийшла.")}</p>
{/if}
{#if canAsk}<div class="ask"><Button kind="ghost" {busy} disabled={busy} onclick={ask}>{t("Спитати другу думку")}</Button></div>{/if}
</div>

<style>
  .line { margin: var(--s2) 0 0; font-size: 0.9rem; max-height: 9.5em; overflow-y: auto; overflow-wrap: anywhere; white-space: pre-line; }
  .line.warn { padding-left: var(--s2); box-shadow: inset 2px 0 0 var(--warn); }
  .ask { margin-top: var(--s1); }
</style>
