<script lang="ts">
  // Параметри, з якими агент просить виконати дію (AH-335): їх написав він, тож видно всі й дослівно.
  // Схоже на пароль — значення приховане від чужих очей, але людина відкриває його сама: дозволяти не прочитане не можна.
  import { t } from "$lib/i18n.svelte";
  import Button from "$lib/ui/Button.svelte";
  let { rows, raw, open, onopen }: { rows: { name: string; value: string; hidden?: boolean }[]; raw: unknown; open: boolean; onopen: () => void } = $props();
  const dark = $derived(rows.some((r) => r.hidden));
  // Невидимі знаки й перемикачі напряму письма — кодом: на вигляд рядок має бути тим, чим він є.
  const plain = (v: unknown) => (JSON.stringify(v, null, 2) ?? "").replace(/[\p{Cf}\p{Co}\p{Cs}\p{Zl}\p{Zp}\u034f\u17b4\u17b5\u180b-\u180f\ufe00-\ufe0d\u{e0100}-\u{e01ef}\u00a0\u2000-\u200a\u202f\u205f\u3000\u007f-\u009f\u115f\u1160\u2800\u3164\uffa0]/gu, (c) => "\\u{" + c.codePointAt(0)!.toString(16) + "}");
</script>

<div class="params selectable"><span class="muted">{t("Параметри ({n}):", { n: rows.length })}</span>
  <dl>{#each rows as r, i (i)}<div><dt><bdi>{r.name}</bdi></dt><dd class={{ muted: r.hidden }}>{#if r.hidden}{t("схоже на пароль чи ключ, значення приховано")}{:else}<bdi>{r.value}</bdi>{/if}</dd></div>{/each}</dl>
  {#if dark && !open}<p><Button onclick={onopen}>{t("Показати приховане")}</Button> <span class="muted">{t("Дозволити можна, лише прочитавши все.")}</span></p>
  {:else if dark}<pre><bdi>{plain(raw)}</bdi></pre>{/if}</div>

<style>
  .params { margin-top: var(--s2); font-size: 0.9rem; overflow-wrap: anywhere; }
  dl { margin: 2px 0 0; }
  dl div { display: flex; gap: var(--s2); }
  dt { color: var(--muted); flex: 0 1 auto; max-width: 45%; }
  dd { margin: 0; flex: 1; white-space: pre-wrap; font-variant-numeric: tabular-nums; }
  p { margin: var(--s2) 0 0; }
  pre { margin: var(--s2) 0 0; white-space: pre-wrap; font-size: var(--f-xs); }
</style>
