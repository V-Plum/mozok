<script lang="ts">
  // Що небезпечно вмикати (AH-256): власник відмічає, чого агенти не мають чіпати ніколи. Mozok лише підказує
  // кандидатів за назвами; список змінює тільки людина, інструмента для агентів немає.
  import { onMount } from "svelte";
  import { core, isWeb, protect as load, protectSave, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { ProtectInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  // bare — без власної картки: усередині кроку майстра; onsaved — майстер перечитує свої кроки
  let { toast, bare = false, onsaved }: { toast: (ok: boolean, text: string) => void; bare?: boolean; onsaved?: () => void } = $props();

  let info = $state<ProtectInfo | null>(null);
  let on = $state<Record<string, boolean>>({}); // позначки кандидатів, як їх бачить людина
  let gone = $state<Record<string, boolean>>({}); // записи поза кандидатами, які людина зняла
  let more = $state(""); // власний запис: id або шаблон
  let busy = $state(false);
  let open = $state(false);
  let quiet = $state(false); // перелік налаштувань, яких не підказуємо
  let failed = $state(false); // ядро не відповіло на перший запит
  let again = $state(false); // згода почати список заново, коли старий файл не читається, або прийняти змінений не через Mozok
  const needAgain = $derived(!!info?.broken || !!info?.unsigned);

  const canAct = $derived(!isWeb || core.web.can_act);
  const adds = $derived([...(info?.candidates ?? []).filter((c) => !c.protected), ...(info?.settings ?? [])].filter((c) => on[c.id]).map((c) => c.id));
  // Кандидата закриває або запис із його id, або шаблон: зняти можна лише запис із точним id.
  const exact = $derived(new Set((info?.candidates ?? []).filter((c) => c.protected && !c.by_pattern).map((c) => c.id)));
  const drops = $derived([...(info?.candidates ?? []).filter((c) => exact.has(c.id) && on[c.id] === false).map((c) => c.id), ...Object.keys(gone).filter((k) => gone[k])]);
  const byGroup = $derived(
    (info?.candidates ?? []).reduce<Record<string, ProtectInfo["candidates"]>>((m, c) => ((m[c.group] ??= []).push(c), m), {}),
  );
  const extras = $derived(more.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean));
  const dirty = $derived(adds.length + drops.length + extras.length > 0);

  function take(next: ProtectInfo) {
    info = next;
    on = Object.fromEntries([...next.candidates.map((c) => [c.id, c.protected]), ...(next.settings ?? []).map((s) => [s.id, false])]);
    gone = {};
    more = "";
    again = false;
  }
  async function first() {
    try {
      take(await load());
      failed = false;
      open = bare; // у налаштуваннях — завжди згорнуто (AH-357): що не так, кажуть підсумок і попередження
    } catch {
      failed = true; // ядро старіше за цю сторінку або мовчить
    }
  }
  onMount(first);
  $effect(() => { if (core.online && failed) first(); });      // ядро повернулось, а списку ще немає
  async function save() {
    busy = true;
    try {
      take(await protectSave([...adds, ...extras], drops, needAgain && again, info?.digest ?? ""));
      toast(true, t("Список захищеного збережено."));
      onsaved?.();
    } catch (e) {
      toast(false, why(e, t("Не вдалося зберегти: ядро не відповіло.")));
      if (needAgain) {
        // список на диску міг змінитись, поки його переглядали: показуємо те, що є зараз, і чекаємо нової згоди
        try {
          take(await load());
        } catch {
          /* ядро мовчить: лишається те, що було на екрані */
        }
      }
    } finally {
      busy = false;
    }
  }
</script>

{#if info}
  <article class={bare ? "form bare" : "card glass-2 rise form"}>
    {#if !bare}
      <div class="field">
        <h3>{t("Що небезпечно вмикати")}</h3>
        <Button kind={needAgain && !open ? "accent" : "ghost"} expanded={open} onclick={() => (open = !open)}>{open ? t("Згорнути") : t("Переглянути")}</Button>
      </div>
    {/if}
    {#if open}<p class="muted">
      {t("Замки, ворота, клапани, сигналізація й сирени закриті для агентів завжди. Але реле воріт чи насос — звичайний вимикач: відмітьте тут те, чого агенти не мають чіпати ніколи, навіть із вашого дозволу.")}
    </p>{/if}
    {#if info.unsigned}
      <p class="warn">{t("Файл списку змінено не через Mozok: можливо, його правили напряму, відновили зі старої копії або сховище паролів саме тоді не відповідало. Записи з файла діють, і разом із ними агентам закрито всі вимикачі, кнопки, скрипти й автоматизації. Перегляньте список нижче: чи нічого не зникло й чи немає зайвого, — і підтвердьте.")}</p>
    {:else if info.broken && info.vanished}
      <p class="warn">{t("Файл списку зник (або Mozok встановлено заново в ту саму теку): що в ньому було, Mozok не знає. Доки ви не почнете список заново, агентам закрито всі вимикачі, кнопки, скрипти й автоматизації.")}</p>
    {:else if info.broken}
      <p class="warn">{t("Попередній список не читається: що в ньому було, Mozok не знає. Доки ви не почнете його заново, агентам закрито всі вимикачі, кнопки, скрипти й автоматизації. Старий файл лишиться поруч копією.")}</p>
    {:else if info.lost}
      <p class="warn">{t("Не прочитано записів списку: {n}. Решта діє; перегляньте, чи нічого не бракує.", { n: info.lost })}</p>
    {/if}
    {#if info.over?.length}<p class="warn">{t("Ці записи не вмістились у список і лежать лише в config.yaml — файлі, який агент може правити. Вони діють, але надійніше об'єднати схожі шаблоном і додати сюди:")} <span class="selectable">{info.over.join(", ")}</span></p>{/if}
    {#if !open}
      <p class="muted num">
        {t("Захищено записів: {n}", { n: info.protected })}{#if info.new}{" · " + t("нових кандидатів: {n}", { n: info.new })}{/if}{#if info.stale}{" · " + t("записів, яким нічого не відповідає: {n}", { n: info.stale })}{/if}{#if !info.reviewed}{" · " + t("ще не переглянуто")}{/if}
      </p>
    {:else}
      {#if info.error}<p class="muted">{info.error}</p>{/if}
      {#each info.groups as g (g.id)}
        {#if byGroup[g.id]?.length}
          <fieldset disabled={!canAct || busy}>
            <legend>{g.title}</legend>
            {#each byGroup[g.id] as c (c.id)}
              <label class="pick">
                <input type="checkbox" bind:checked={on[c.id]} disabled={c.protected && c.by_pattern} />
                <span class="it">
                  <span class="selectable">{c.name}{#if c.new}<span class="new">{t("нове")}</span>{/if}</span>
                  <span class="muted id selectable">{c.id}{#if c.protected && c.by_pattern}{" · " + t("закрито шаблоном")}{/if}</span>
                </span>
              </label>
            {/each}
          </fieldset>
        {/if}
      {/each}
      {#if info.hidden}<p class="muted">{t("Ще {n} кандидатів не вмістилось у перелік: додайте потрібні нижче за id або шаблоном.", { n: info.hidden })}</p>{/if}
      {#if info.settings?.length}
        <div class="field">
          <span class="muted">{t("Налаштувань пристроїв і камер серед підказок немає: {n}.", { n: info.settings.length })}</span>
          <Button kind="ghost" expanded={quiet} onclick={() => (quiet = !quiet)}>{quiet ? t("Сховати") : t("Показати")}</Button>
        </div>
        {#if quiet}
          <fieldset disabled={!canAct || busy}>
            <legend>{t("Налаштування пристроїв")}</legend>
            {#each info.settings as s (s.id)}
              <label class="pick">
                <input type="checkbox" bind:checked={on[s.id]} />
                <span class="it"><span class="selectable">{s.name}</span><span class="muted id selectable">{s.id}</span></span>
              </label>
            {/each}
          </fieldset>
        {/if}
      {/if}
      {#if !info.candidates.length && !info.error}<p class="muted">{t("За назвами нічого небезпечного не знайдено. Якщо таке є, додайте його нижче за id.")}</p>{/if}
      {#if info.extra.length}
        <fieldset disabled={!canAct || busy}>
          <legend>{t("Інші записи списку")}</legend>
          {#each info.extra as x (x.pattern)}
            <label class="pick">
              <input type="checkbox" checked={!gone[x.pattern]} onchange={(e) => (gone[x.pattern] = !e.currentTarget.checked)} />
              <span class="it">
                <span class="selectable">{x.name || x.pattern}</span>
                <span class="muted id selectable">
                  {x.name ? x.pattern + " · " : ""}{x.matches === null ? "" : x.exact ? (x.matches ? "" : t("такої сутності зараз немає")) : t("підпадає сутностей: {n}", { n: x.matches })}
                </span>
              </span>
            </label>
          {/each}
        </fieldset>
      {/if}
      {#if canAct}
        <label class="field"><span>{t("Додати за id або шаблоном")}</span>
          <input type="text" bind:value={more} autocomplete="off" spellcheck="false" placeholder="switch.gate_relay, automation.gates_*" />
        </label>
        {#if info.unsigned}
          <label class="pick"><input type="checkbox" bind:checked={again} /> <span>{t("Список переглянуто: приймаю його таким, як він є зараз, разом із моїми позначками.")}</span></label>
        {:else if info.broken}
          <label class="pick"><input type="checkbox" bind:checked={again} /> <span>{t("Я розумію, що попередній список втрачено, і починаю його заново з того, що відмічено вище.")}</span></label>
        {/if}
        <div class="row">
          <Button kind="accent" {busy} disabled={needAgain && !again} onclick={save}>
            {info.unsigned ? t("Прийняти список") : info.broken ? t("Почати список заново") : dirty ? t("Зберегти") : info.reviewed ? t("Переглянуто, без змін") : t("Нічого не додавати")}
          </Button>
          {#if dirty}<span class="muted num">{t("додати: {a} · зняти: {d}", { a: adds.length + extras.length, d: drops.length })}</span>{/if}
        </div>
      {:else}
        <p class="muted">{t("Цей пристрій може лише дивитись.")}</p>
      {/if}
      <p class="muted">{t("Список змінюєте лише ви у вікні Mozok: інструмента для агентів немає, а кожна зміна лишається в журналі.")}
        {info.sealed ? t("Файл списку запечатано: зміну не через Mozok буде видно.") : info.sealed === false && !needAgain ? t("Печатки на файлі списку немає: сховище паролів недоступне.") : ""}</p>
    {/if}
  </article>
{:else if failed}
  <article class={bare ? "form bare" : "card glass-2 rise form"}>
    {#if !bare}<h3>{t("Що небезпечно вмикати")}</h3>{/if}
    <p class="muted">{t("Ядро не віддало список захищеного. Спробуйте відкрити сторінку ще раз.")}</p>
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  .form.bare { padding: 0; }
  h3 { font-size: var(--f-m); font-weight: 600; margin: 0; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .row { display: flex; gap: var(--s3); flex-wrap: wrap; align-items: center; }
  fieldset { border: 0; margin: 0; padding: 0; display: grid; gap: 2px; min-width: 0; }
  legend { padding: 0 0 var(--s1); font-size: var(--f-s); font-weight: 600; }
  .pick { display: flex; gap: var(--s3); align-items: flex-start; padding: var(--s2) var(--s2); border-radius: var(--r-s); min-height: 40px; }
  .pick:hover { background: var(--hover); }
  .pick input { margin-top: 2px; flex: none; width: 20px; height: 20px; accent-color: var(--accent); }
  .it { display: grid; min-width: 0; gap: 1px; }
  .id { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .new { margin-left: var(--s2); padding: 0 6px; border-radius: 999px; font-size: var(--f-xs); box-shadow: inset 0 0 0 1px var(--accent); color: var(--text); }
  .warn { color: var(--crit); }
  input[type="text"] {
    width: min(380px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
    user-select: text; -webkit-user-select: text;
  }
  input[type="text"]:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
</style>
