<script lang="ts">
  import type { ChatsInfo } from "$lib/types";
  import { limitName, limitTip } from "./names";
  let { quota, title }: { quota: ChatsInfo["limits"] | undefined; title: string } = $props();
</script>

{#if quota}
  <div class="limits" {title}>
    {#each quota.items as l (l.id)}
      <div class={["limit", { hot: !l.expired && l.used >= 85, old: l.expired }]} title={limitTip(l)}>
        <span>{limitName(l.id)}</span>
        <span class="meter"><i style:width={(l.expired ? 0 : Math.min(100, l.used)) + "%"}></i></span>
        <span class="num">{l.expired ? "—" : Math.round(l.used) + "%"}</span>
      </div>
    {/each}
  </div>
{/if}

<style>
  .limits { margin-left: auto; display: flex; gap: var(--s4); flex-wrap: wrap; }
  .limit { display: flex; align-items: center; gap: var(--s2); color: var(--muted); }
  .limit.old { opacity: 0.55; }
  .meter { width: 56px; height: 5px; border-radius: 999px; background: var(--hover); overflow: hidden; box-shadow: inset 0 0 0 1px var(--line); }
  .meter i { display: block; height: 100%; border-radius: 999px; background: var(--accent); transition: width var(--t-fast) var(--ease); }
  .hot .meter i { background: var(--warn); }
</style>
