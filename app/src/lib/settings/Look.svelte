<script lang="ts">
  // Вигляд: мова, тема, акцент, щільність, анімації.
  import { t } from "$lib/i18n.svelte";
  import { ACCENTS, prefs } from "$lib/prefs.svelte";
  import Seg from "$lib/ui/Seg.svelte";
</script>

<article class="card glass-2 rise form">
  <h3>{t("Вигляд")}</h3>
  <div class="field"><span>{t("Мова")}</span>
    <Seg bind:value={prefs.lang} label={t("Мова")}
         options={[["system", t("Як у системі")], ["uk", "Українська"], ["en", "English"]]} />
  </div>
  <div class="field"><span>{t("Тема")}</span>
    <Seg bind:value={prefs.theme} label={t("Тема")}
         options={[["system", t("Як у системі")], ["light", t("Світла")], ["dark", t("Темна")]]} />
  </div>
  <div class="field"><span>{t("Акцент")}</span>
    <div class="swatches">
      {#each ACCENTS as a (a.hue)}
        <button class={["swatch", { on: prefs.hue === a.hue }]} style:--h={a.hue}
                aria-label={t(a.name)} title={t(a.name)} onclick={() => (prefs.hue = a.hue)}></button>
      {/each}
      <input type="range" min="0" max="360" bind:value={prefs.hue} aria-label={t("Свій відтінок")} />
    </div>
  </div>
  <div class="field"><span>{t("Прозорість")}</span>
    <Seg bind:value={prefs.glass} label={t("Прозорість")} options={[[true, t("Скло")], [false, t("Суцільно")]]} />
  </div>
  <div class="field"><span>{t("Щільність")}</span>
    <Seg bind:value={prefs.compact} label={t("Щільність")} options={[[false, t("Звичайна")], [true, t("Щільна")]]} />
  </div>
  <div class="field"><span>{t("Анімації")}</span>
    <Seg bind:value={prefs.anim} label={t("Анімації")} options={[["system", t("Як у системі")], ["on", t("Увімкнено")], ["off", t("Вимкнено")]]} />
  </div>
</article>

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .form { padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  input::placeholder { color: var(--faint); }
  .swatches { display: flex; align-items: center; gap: var(--s2); }
  .swatch {
    width: 22px; height: 22px; border-radius: 50%; border: 0; background: oklch(0.68 0.13 var(--h));
    transition: transform var(--t-fast) var(--ease), box-shadow var(--t-fast);
  }
  .swatch:hover { transform: scale(1.1); }
  .swatch.on { box-shadow: 0 0 0 2px rgb(var(--surface)), 0 0 0 4px oklch(0.68 0.13 var(--h)); }
  input[type="range"] { width: 120px; accent-color: var(--accent); }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
  }
</style>
