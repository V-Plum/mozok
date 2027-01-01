<script lang="ts" module>
  const SEEN = "cc.tour";
  export const tourSeen = () => { try { return localStorage.getItem(SEEN) === "1"; } catch { return true; } };
</script>

<script lang="ts">
  // Перші кроки після майстра (AH-214): кілька речень про розділи. Сторінка за карткою жива — можна клацати далі самому.
  import { onMount, tick } from "svelte";
  import { fly } from "svelte/transition";
  import { core, remote } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import Button from "$lib/ui/Button.svelte";

  let { pages, onpage, onclose }: { pages: string[]; onpage: (id: string) => void; onclose: () => void } = $props();

  // Лише розділи, які в цьому домі є; тексти — що тут видно й що можна зробити.
  const ALL: { page: string; title: () => string; text: () => string }[] = [
    { page: "overview", title: () => t("Огляд"), text: () => t("Тут увесь стан дому: зелене — усе гаразд, жовте чи червоне — є проблема, і картка з нею розкрита. Mozok перевіряє все сам, натискати нічого не треба.") },
    { page: "inbox", title: () => t("Вхідні"), text: () => t("Усе, що чекає саме на вас: запити агентів на дозвіл, завершені розмови й проблеми. Порожньо — отже, нічого робити не треба.") },
    { page: "agents", title: () => t("Агенти"), text: () => t("Розмова з агентом звичайними словами: «чому вночі вимикалось опалення», «зроби, щоб світло вмикалось раніше». Перш ніж щось змінити, він питає дозволу. Тут же доручення за розкладом і те, що агент запам'ятав.") },
    { page: "updates", title: () => t("Оновлення"), text: () => t("Що можна оновити в Home Assistant, з примітками до версій. Mozok нічого не встановлює без вашого натискання.") },
    { page: "backups", title: () => t("Бекапи"), text: () => t("Копії важливих тек за розкладом: дзеркало, архів або історія версій. Додайте першу копію — і Mozok попередить, якщо вона задавніє.") },
    { page: "journal", title: () => t("Журнал"), text: () => t("Хто й що зробив: ви, агенти чи сам Mozok. Якщо щось змінилось несподівано, дивіться сюди.") },
  ];
  const off = $derived([
    ...(core.features?.home === false ? [t("Home Assistant — у «Налаштуваннях», картка «Home Assistant». Без нього Mozok стежить лише за цим комп'ютером.")] : []),
    ...(!pages.includes("network") ? [t("Мережа: під'єднайте роутер у «Налаштуваннях», і з'явиться розділ зі станом інтернету, точок доступу й клієнтів.")] : []),
    ...(!pages.includes("jobs") ? [t("Завдання: розділ з'явиться разом із першою копією або плагіном зі своїм розкладом.")] : []),
  ]);
  const steps = $derived([
    ...ALL.filter((s) => pages.includes(s.page)).map((s) => ({ page: s.page, title: s.title(), text: s.text(), list: [] as string[] })),
    { page: "settings", title: t("Налаштування"), text: remote() ? t("Вигляд, мова й сповіщення цього пристрою.") : t("Вигляд, сповіщення, доступ із телефона й майстер, якщо щось лишилось на потім. Швидкий пошук усього — Ctrl+K."), list: off },
  ]);

  let at = $state(0);
  let card = $state<HTMLElement>();
  const before = document.activeElement; // куди повернути фокус, коли картка зникне
  const step = $derived(steps[Math.min(at, steps.length - 1)]);
  const last = $derived(at >= steps.length - 1);
  function go(n: number) {
    at = Math.max(0, Math.min(n, steps.length - 1));
    onpage(steps[at].page);
    void tick().then(() => { if (!card?.contains(document.activeElement)) card?.focus(); }); // «Назад» на першому кроці зникає разом із фокусом
  }
  function end() {
    try { localStorage.setItem(SEEN, "1"); } catch {}
    onclose();
    // Кнопка, що відкрила картку, зазвичай зникла разом зі своєю сторінкою: тоді — на розділ, який відкрито
    void tick().then(() => (before instanceof HTMLElement && before !== document.body && before.isConnected ? before : document.querySelector<HTMLElement>("nav [aria-current]"))?.focus());
  }
  onMount(() => go(0));
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<aside class="tour glass-3" bind:this={card} tabindex="-1" onkeydown={(e) => { if (e.key === "Escape") { e.stopPropagation(); end(); } }} aria-label={t("Перші кроки")} transition:fly={{ y: 24, duration: prefs.motion ? 200 : 0 }}>
  <div class="top"><span class="muted num">{t("Перші кроки")} · {t("{a} з {b}", { a: at + 1, b: steps.length })}</span>
    <button class="x" onclick={end} aria-label={t("Закрити")}>×</button></div>
  <div class="say" aria-live="polite">
    <h3>{step.title}</h3>
    <p>{step.text}</p>
    {#if step.list.length}
      <p class="muted">{t("Що ще можна ввімкнути:")}</p>
      <ul>{#each step.list as x (x)}<li>{x}</li>{/each}</ul>
    {/if}
  </div>
  <div class="row">
    {#if at > 0}<Button kind="ghost" onclick={() => go(at - 1)}>{t("Назад")}</Button>{/if}
    <span class="grow"></span>
    {#if !last}<Button kind="ghost" onclick={end}>{t("Пропустити")}</Button>{/if}
    <Button kind="accent" onclick={() => (last ? end() : go(at + 1))}>{last ? t("Готово") : t("Далі")}</Button>
  </div>
</aside>

<style>
  .tour:focus { outline: none; }
  .tour { position: fixed; z-index: 9; /* нижче за вікна підтвердження: сторінка за карткою жива */ left: 50%; bottom: var(--s5); translate: -50% 0; width: min(460px, calc(100vw - 2 * var(--s3))); max-height: min(70dvh, 420px); overflow-y: auto;
          display: grid; gap: var(--s3); padding: var(--s4); border-radius: var(--r-l); background: rgb(var(--surface) / 0.98); }
  .top, .row { display: flex; align-items: center; gap: var(--s2); }
  .top { justify-content: space-between; font-size: var(--f-s); }
  .say { display: grid; gap: var(--s2); }
  h3 { font-size: var(--f-l); font-weight: 600; }
  ul { margin: 0; padding-left: var(--s4); display: grid; gap: var(--s1); color: var(--muted); font-size: var(--f-s); }
  .grow { flex: 1; }
  .x { width: 32px; height: 32px; border: 0; border-radius: 50%; background: none; color: var(--muted); font-size: 20px; line-height: 1; }
  .x:hover { background: var(--hover); }
  @media (max-width: 760px) { .tour { bottom: calc(80px + env(safe-area-inset-bottom)); } .x { width: 44px; height: 44px; margin: calc(-1 * var(--s2)); } }
</style>
