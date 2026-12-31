<script lang="ts">
  // Каталог готових плагінів, що їдуть разом із Mozok (AH-189): «Додати» кладе плагін у теку, вмикає його людина окремо.
  import { t } from "$lib/i18n.svelte";
  import { words, type PluginOffer } from "$lib/plugins";
  import Button from "$lib/ui/Button.svelte";

  let { offers, busy, onadd }: { offers: PluginOffer[]; busy: string | null; onadd: (o: PluginOffer) => void } = $props();
</script>

<section class="shelf">
  <h4>{t("Каталог")}</h4>
  <p class="muted">{t("Готові плагіни Mozok. Вони лише стежать і попереджають: нічого в домі не вмикають і коду не мають.")}</p>
  {#each offers as o (o.id)}
    <div class="offer">
      <div><p>{words(o, o.name)}</p><p class="muted">{words(o, o.summary)}</p></div>
      <Button label={t("Додати плагін «{name}»", { name: words(o, o.name) })} busy={busy === o.id} disabled={busy !== null} onclick={() => onadd(o)}>{t("Додати")}</Button>
    </div>
  {/each}
</section>

<style>
  .shelf { display: grid; gap: var(--s2); padding-top: var(--s3); border-top: 1px solid var(--line); }
  h4 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  .offer { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
  .offer > div { min-width: 0; }
</style>
