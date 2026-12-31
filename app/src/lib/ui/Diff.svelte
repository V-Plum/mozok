<script lang="ts">
  // Зміни файла «було / стало» (AH-224): рядки дифу готує ядро, тут лише колір і згортання.
  import { t } from "$lib/i18n.svelte";
  import type { FileDiff } from "$lib/types";

  let { diff, limit = 14 }: { diff: FileDiff; limit?: number } = $props();
  let all = $state(false);
  const shown = $derived(all ? diff.lines : diff.lines.slice(0, limit));
  const hidden = $derived(diff.lines.length - shown.length);
  const kind = (l: string) => (l.startsWith("@@") ? "hunk" : l[0] === "+" ? "add" : l[0] === "-" ? "del" : "");
  function hunk(l: string): string {
    const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(l);
    return m ? t("рядок {n}", { n: m[2] }) : /^@@ (.+) @@$/.exec(l)?.[1] ?? "⋯";      // правка Codex на кілька файлів: заголовок — назва файла
  }
</script>

<div class="diff">
  <div class="head">
    <span class="path selectable" title={diff.path}>{diff.path}</span>
    {#if diff.new}<span class="tag">{t("новий файл")}</span>{/if}
    {#if diff.replaces}<span class="tag warn" title={t("Файл уже існує: його вміст буде замінено повністю. Старого вмісту тут не показано.")}>{t("замінює наявний файл")}</span>{/if}
    {#if diff.unsure}<span class="tag warn" title={t("Mozok не бачить файлів агента: якщо такий файл уже є, його вміст буде замінено повністю.")}>{t("може замінити файл")}</span>{/if}
    {#if diff.everywhere !== undefined}<span class="tag warn" title={t("Заміна в усьому файлі; показано перше місце.")}>{diff.everywhere > 1 ? t("усюди: {n} місць", { n: diff.everywhere }) : t("усюди у файлі")}</span>{/if}
    <span class="num add">+{diff.added}</span><span class="num del">−{diff.removed}</span>
  </div>
  <div class="body selectable">
    {#each shown as l, i (i)}
      {#if kind(l) === "hunk"}<div class="hunk">{hunk(l)}</div>
      {:else}<div class={kind(l)}><i>{l[0] === " " ? "" : l[0]}</i><span>{l.slice(1) || " "}</span></div>{/if}
    {/each}
  </div>
  {#if hidden > 0 || all && diff.lines.length > limit || diff.more}
    <div class="foot">
      {#if hidden > 0}<button onclick={() => (all = true)}>{t("Показати ще {n} рядків", { n: hidden })}</button>
      {:else if diff.lines.length > limit}<button onclick={() => (all = false)}>{t("Згорнути")}</button>{/if}
      {#if diff.more}<span class="muted">{t("…і ще {n} рядків не показано", { n: diff.more })}</span>{/if}
    </div>
  {/if}
</div>

<style>
  .diff { border-radius: 10px; overflow: hidden; background: color-mix(in srgb, var(--text) 5%, transparent); font-size: var(--f-xs); }
  .head { display: flex; align-items: center; gap: var(--s2); padding: 5px var(--s3); border-bottom: 1px solid var(--line); }
  .path { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; direction: rtl; text-align: left; font-family: var(--mono, ui-monospace, Consolas, monospace); }
  .tag { padding: 0 8px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); font-size: 11px; white-space: nowrap; }
  .tag.warn { background: color-mix(in oklch, var(--warn) 22%, transparent); color: var(--text); }
  .num { font-weight: 600; }
  .head .add { color: var(--ok); }
  .head .del { color: var(--crit); }
  .body { font-family: var(--mono, ui-monospace, Consolas, monospace); line-height: 1.5; max-height: min(52vh, 34em); overflow: auto; padding: 3px 0; }
  .body div { display: flex; white-space: pre-wrap; overflow-wrap: anywhere; padding: 0 var(--s3) 0 0; }
  .body i { flex: none; width: 22px; text-align: center; font-style: normal; color: var(--faint); user-select: none; -webkit-user-select: none; }
  .body .add { background: color-mix(in oklch, var(--ok) 16%, transparent); }
  .body .del { background: color-mix(in oklch, var(--crit) 15%, transparent); }
  .body .add i { color: var(--ok); }
  .body .del i { color: var(--crit); }
  .hunk { padding: 2px var(--s3) 2px 22px !important; color: var(--faint); font-family: inherit; font-size: 11px; }
  .foot { display: flex; align-items: center; gap: var(--s3); padding: 4px var(--s3); border-top: 1px solid var(--line); }
  .foot button { border: 0; background: none; padding: 0; color: var(--accent); font-size: 11px; text-decoration: underline; text-underline-offset: 3px; }
  .foot .muted { font-size: 11px; }
</style>
