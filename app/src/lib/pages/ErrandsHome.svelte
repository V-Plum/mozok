<script lang="ts">
  // «Агенти → Доручення»: дошка (AH-234) і доручення за розкладом (AH-203).
  import { t } from "$lib/i18n.svelte";
  import Board from "$lib/board/Board.svelte";
  import Errands from "$lib/pages/Errands.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast, onchat }: { toast: (ok: boolean, text: string) => void; onchat: (id: string) => void } = $props();
  let tab = $state<"board" | "schedule">(localStorage.getItem("cc.errands") === "schedule" ? "schedule" : "board");
  $effect(() => localStorage.setItem("cc.errands", tab));
</script>

<div class="top"><Seg bind:value={tab} label={t("Доручення")} options={[["board", t("Дошка")], ["schedule", t("За розкладом")]]} /></div>
{#if tab === "board"}<Board {toast} {onchat} />{:else}<Errands {toast} {onchat} />{/if}

<style>
  .top { margin-bottom: var(--s3); }
</style>
