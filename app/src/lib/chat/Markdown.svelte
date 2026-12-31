<script lang="ts">
  // Відповідь або план агента: розмічений текст зі своїми стилями.
  import { md } from "./markdown";
  let { text, seq, live = false, plan = false, folded = false }: { text: string; seq?: number; live?: boolean; plan?: boolean; folded?: boolean } = $props();
</script>

{#if plan}
  <!-- eslint-disable-next-line svelte/no-at-html-tags -->
  <div class={["plan", "selectable", { folded }]}>{@html md(text)}</div>
{:else}
  <!-- eslint-disable-next-line svelte/no-at-html-tags -->
  <div class={["msg", "agent", "selectable", { live }]} data-seq={seq}>{@html md(text)}{#if live}<i class="caret"></i>{/if}</div>
{/if}

<style>
  :is(.msg.agent, .plan) :global(.code) { position: relative; margin: var(--s2) 0; }
  :is(.msg.agent, .plan) :global(.code pre) { margin: 0; }
  :is(.msg.agent, .plan) :global(.code .copy) { position: absolute; top: 6px; right: 6px; border: 0; border-radius: 8px; padding: 2px 9px; font-size: 11px; background: rgb(var(--surface)); color: var(--muted); box-shadow: inset 0 0 0 1px var(--line); opacity: 0; transition: opacity var(--t-fast); }
  :is(.msg.agent, .plan) :global(.code:hover .copy), :is(.msg.agent, .plan) :global(.code .copy:focus-visible) { opacity: 1; }
  :is(.msg.agent, .plan) :global(.code .copy:hover) { color: var(--text); }
  :is(.msg.agent, .plan) :global(.code .lang) { position: absolute; top: 7px; right: 12px; font-size: 10px; color: var(--faint); text-transform: lowercase; transition: opacity var(--t-fast); }
  :is(.msg.agent, .plan) :global(.code:hover .lang) { opacity: 0; }
  :is(.msg.agent, .plan) :global(.code .c) { color: var(--faint); font-style: italic; }
  :is(.msg.agent, .plan) :global(.code .s) { color: var(--viz-3); }
  :is(.msg.agent, .plan) :global(.code .n) { color: var(--viz-2); }
  :is(.msg.agent, .plan) :global(.code .k) { color: var(--viz-1); font-weight: 600; }
  .msg { max-width: 860px; line-height: 1.55; animation: rise 260ms var(--ease) both; }
  .msg.agent { font-size: var(--f-m); overflow-wrap: anywhere; }
  :is(.msg.agent, .plan) :global(p) { margin: 0 0 var(--s2); }
  :is(.msg.agent, .plan) :global(p:last-child) { margin-bottom: 0; }
  :is(.msg.agent, .plan) :global(h4) { margin: var(--s3) 0 var(--s1); font-size: var(--f-m); font-weight: 650; }
  :is(.msg.agent, .plan) :global(ul), :is(.msg.agent, .plan) :global(ol) { margin: 0 0 var(--s2); padding-left: 22px; }
  :is(.msg.agent, .plan) :global(li) { margin: 2px 0; }
  :is(.msg.agent, .plan) :global(code) { font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: 0.9em; background: var(--hover); border-radius: 6px; padding: 1px 5px; }
  :is(.msg.agent, .plan) :global(pre) { margin: var(--s2) 0; padding: var(--s3); background: var(--hover); border-radius: var(--r-s); overflow-x: auto; box-shadow: inset 0 0 0 1px var(--line); }
  :is(.msg.agent, .plan) :global(pre code) { background: none; padding: 0; white-space: pre; }
  :is(.msg.agent, .plan) :global(.url) { color: var(--faint); font-size: 0.9em; }
  .caret { display: inline-block; width: 7px; height: 1em; margin-left: 2px; vertical-align: text-bottom; background: var(--accent); border-radius: 2px; animation: breathe 0.9s var(--ease) infinite; }
  .plan { border-left: 2px solid var(--accent); padding-left: var(--s3); max-height: 60vh; overflow: auto; }
  .plan.folded { max-height: 7.5em; overflow: hidden; mask-image: linear-gradient(#000 60%, transparent); }
  @media (max-width: 760px) {
    .plan { max-height: none; }
  }
</style>
