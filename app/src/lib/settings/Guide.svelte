<script lang="ts">
  // Майстер налаштування й перші кроки — відкрити ще раз.
  import { core } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import Button from "$lib/ui/Button.svelte";

  let { onwizard, ontour }: { onwizard: () => void; ontour: () => void } = $props();
</script>

<article class="card glass-2 rise form">
  <h3>{t("Майстер налаштування")}</h3>
  <div class="field"><span>{core.features?.agents !== false ? t("Перевірить кожен крок і доведе до кінця те, що лишилось, разом з агентом.") : t("Перевірить кожен крок і покаже, що лишилось.")}</span>
    <Button onclick={onwizard}>{t("Відкрити майстер")}</Button></div>
  <div class="field"><span>{t("Коротко про розділи: що де видно й що ще можна ввімкнути.")}</span>
    <Button onclick={ontour}>{t("Перші кроки")}</Button></div>
</article>

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .form { padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
  }
</style>
