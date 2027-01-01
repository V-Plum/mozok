<script lang="ts">
  // Доручення агентам за розкладом (AH-203): підказка, розклад і бюджет. У свій час ядро відкриває звичайну розмову;
  // підсумок приходить у «Вхідні». Правка файлів і команди чекають дозволу власника; безпечні дії Mozok і ті, що мають правило, йдуть одразу.
  import { onMount } from "svelte";
  import { core, errandsGet, errandsPost, isWeb, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { ruleName, toolName } from "$lib/tool";
  import { cli, effortName, MODEL } from "$lib/chat/names";
  import { budgetText } from "$lib/budget";
  import { codexHints } from "$lib/roles/codex";
  import type { ActionDef, Errand, ErrandsInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  let { toast, onchat }: { toast: (ok: boolean, text: string) => void; onchat: (id: string) => void } = $props();

  const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"] as const;
  const dayName = (d: string) => (({ mon: t("понеділок"), tue: t("вівторок"), wed: t("середа"), thu: t("четвер"), fri: t("п'ятниця"), sat: t("субота"), sun: t("неділя") } as Record<string, string>)[d] ?? d);

  let info = $state<ErrandsInfo | null>(null);
  let busy = $state<string | null>(null);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let editing = $state<string | null>(null);      // id доручення у формі; "new" — нове
  const blank = () => ({ title: "", prompt: "", every: "daily" as "daily" | (typeof DAYS)[number], at: "07:00", cwd: "", provider: "claude", model: "", effort: "", role: "", minutes: "20" as string | number | null, steps: "60" as string | number | null, telegram: false, limit: "" as string | number | null });
  let form = $state(blank());
  const canAct = $derived(!isWeb || core.web.level === "full"); // розмови й термінал агентів — лише повний рівень (AH-257)
  // Хто виконує доручення (AH-345): моделі й зусилля — того агента, якого вибрано. Ядро старіше — лише Claude Code.
  const agents = $derived(info?.agents ?? (info ? [{ id: "claude", models: info.models.map((m) => ({ id: m, title: m, efforts: undefined as string[] | undefined })), efforts: info.efforts }] : []));
  const agent = $derived(agents.find((a) => a.id === form.provider));
  const efforts = $derived(agent?.models.find((m) => m.id === form.model)?.efforts ?? agent?.efforts ?? []);
  const modelName = (id: string, provider?: string) => MODEL[id] ?? agents.find((a) => a.id === (provider ?? "claude"))?.models.find((m) => m.id === id)?.title ?? id;

  async function load() {
    try { info = await errandsGet(); } catch { /* ядро перезапускається: наступне опитування підхопить */ }
  }
  onMount(() => {
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  });

  const num = (v: string | number | null) => (String(v ?? "").trim() === "" ? 0 : Number(v));
  const bad = $derived((["minutes", "steps", "limit"] as const).some((k) => {
    const v = num(form[k]);
    return !Number.isInteger(v) || v < 0 || v > (info?.budget_max?.[k] ?? Infinity);
  }) || !(num(form.minutes) || num(form.steps)) || !form.title.trim() || !form.prompt.trim() || !/^\d{1,2}:\d{2}$/.test(form.at));

  function edit(e?: Errand) {
    if (!e) { form = blank(); form.provider = info?.agent ?? "claude"; form.minutes = String(info?.default_budget.minutes ?? 20); form.steps = String(info?.default_budget.steps ?? 60); editing = "new"; return; }
    const [day, at] = e.weekly ? e.weekly.split(" ") : ["daily", e.daily ?? "07:00"];
    form = { title: e.title, prompt: e.prompt, every: day as typeof form.every, at, cwd: e.cwd, provider: e.provider ?? "claude", model: e.model, effort: e.effort ?? "", role: e.role ?? "", telegram: e.telegram === true,
             minutes: String(e.budget.minutes ?? ""), steps: String(e.budget.steps ?? ""), limit: String(e.budget.limit ?? "") };
    editing = e.id;
  }
  async function act(key: string, body: Record<string, unknown>, done?: string): Promise<ErrandsInfo | null> {
    busy = key;
    try {
      info = await errandsPost(body);
      if (done) toast(true, done);
      return info;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return null;
    } finally {
      busy = null;
    }
  }
  async function save() {
    const schedule = form.every === "daily" ? { daily: form.at } : { weekly: form.every + " " + form.at };
    const r = await act("save", { save: { ...(editing !== "new" ? { id: editing } : {}), title: form.title, prompt: form.prompt, ...schedule, cwd: form.cwd, provider: form.provider, model: form.model, effort: form.effort, role: form.role, telegram: form.telegram,
                                         budget: { minutes: num(form.minutes), steps: num(form.steps), limit: num(form.limit) } } }, t("Доручення збережено."));
    if (r) editing = null;
  }
  async function run(e: Errand) {
    const r = await act(e.id, { run: e.id }, t("Агент узявся: підсумок прийде у «Вхідні»."));
    if (r?.opened) onchat(r.opened);
  }
  function remove(e: Errand) {
    ask = { def: { id: "errand.remove", title: t("Видалити доручення"), target: e.title, risk: "confirm", running: false, summary: t("Розклад зникне. Розмови з попередніми підсумками лишаться.") },
            run: () => { ask = null; act(e.id, { remove: e.id }, t("Доручення видалено.")); } };
  }
  const when = (e: Errand) => (e.weekly ? t("щотижня, {day} о {at}", { day: dayName(e.weekly.split(" ")[0]), at: e.weekly.split(" ")[1] }) : t("щодня о {at}", { at: e.daily ?? "" }));
  const stamp = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  function last(e: Errand): string {
    if (!e.last) return t("ще не запускалось");
    const what = e.last.ok === true ? t("розмову відкрито") : e.last.ok === false ? t("не запустилось") : t("пропущено");
    return `${stamp(e.last.at)} · ${what}` + (e.last.ok !== true && e.last.note ? ` (${e.last.note})` : "");
  }
</script>

<div class="wrap">
  <article class="card glass-2 rise">
    <header>
      <div>
        <h3>{t("Доручення агентам")}</h3>
        <p class="muted">{t("У свій час Mozok відкриває розмову агента з вашою підказкою. Підсумок приходить у «Вхідні». Правка файлів і команди чекають вашого дозволу; безпечні дії Mozok і ті, на які ви дали правило «завжди» чи «на годину», агент робить одразу. Бюджет не дає дорученню з'їсти ліміт підписки. Mozok тримає {n} останні підсумки доручення: прочитані старіші закриває, а розмову, де ви писали самі, не чіпає.", { n: info?.keep ?? 3 })}</p>
      </div>
      {#if canAct && editing === null}<Button kind="accent" disabled={(info?.items.length ?? 0) >= (info?.max ?? 0)} onclick={() => edit()}>{t("Нове доручення")}</Button>{/if}
    </header>

    {#if editing !== null && info}
      <div class="form">
        <label><span class="muted">{t("Назва")}</span><input bind:value={form.title} maxlength="60" spellcheck="false" placeholder={t("Ранковий огляд")} /></label>
        <label><span class="muted">{t("Що зробити")}</span>
          <textarea bind:value={form.prompt} rows="5" maxlength={info.max_prompt} placeholder={t("Подивись, що сталося за ніч: проблеми, оновлення, незвичні події. Коротко, списком; якщо щось варто полагодити — запропонуй план.")}></textarea></label>
        <div class="row">
          <label><span class="muted">{t("Коли")}</span>
            <select bind:value={form.every}><option value="daily">{t("щодня")}</option>{#each DAYS as d (d)}<option value={d}>{t("щотижня, {day}", { day: dayName(d) })}</option>{/each}</select></label>
          <label><span class="muted">{t("Час")}</span><input type="time" bind:value={form.at} /></label>
        </div>
        <div class="row">
          {#if agents.length > 1 || !agent}
            <label><span class="muted">{t("Агент")}</span>
              <select value={form.provider} onchange={(e) => { form.provider = e.currentTarget.value; form.model = form.effort = ""; }}>
                {#if !agent}<option value={form.provider} disabled>{["claude", "codex"].includes(form.provider) ? t("{cli}: немає на комп'ютері", { cli: cli(form.provider) }) : t("невідомий: виберіть іншого")}</option>{/if}
                {#each agents as a (a.id)}<option value={a.id}>{cli(a.id)}</option>{/each}</select></label>
          {/if}
          <label><span class="muted">{t("Модель")}</span>
            <select value={form.model} onchange={(e) => { form.model = e.currentTarget.value; if (form.effort && !efforts.includes(form.effort)) form.effort = ""; }}><option value="">{t("типова")}</option>
              {#if form.model && !agent?.models.some((m) => m.id === form.model)}<option value={form.model}>{modelName(form.model, form.provider)}</option>{/if}{#each agent?.models ?? [] as m (m.id)}<option value={m.id}>{MODEL[m.id] ?? m.title}</option>{/each}</select></label>
          <label><span class="muted">{t("Зусилля")}</span>
            <select bind:value={form.effort}><option value="">{t("типове")}</option>{#if form.effort && !efforts.includes(form.effort)}<option value={form.effort}>{effortName(form.effort)}</option>{/if}{#each efforts as x (x)}<option value={x}>{effortName(x)}</option>{/each}</select></label>
        </div>
        {#if form.provider === "codex" && !form.role}<p class="muted hint">{t("Codex читає файли командами, тож про кожне читання теж питає дозволу, а пошук в інтернеті має лише з роллю, у якій його ввімкнено. Дім через Mozok він бачить без запитів.")}</p>{/if}
        {#if info.roles?.length}
          <label><span class="muted">{t("Роль")}</span>
            <select bind:value={form.role}>{#if form.role && !info.roles.some((r) => r.id === form.role)}<option value={form.role} disabled>{t("невідома: виберіть іншу")}</option>{/if}<option value="">{t("звичайний агент")}</option>{#each info.roles.filter((r) => !r.hidden || r.id === form.role) as r (r.id)}<option value={r.id}>{r.title}</option>{/each}</select></label>
          {#if form.role}<p class="muted hint">{info.roles.find((r) => r.id === form.role)?.note ?? ""}</p>{/if}
          {#if form.provider === "codex"}{#each codexHints(info.roles.find((r) => r.id === form.role)) as hint (hint)}<p class="muted hint">{hint}</p>{/each}{/if}
        {/if}
        <label><span class="muted">{t("Робоча тека")}</span><input bind:value={form.cwd} spellcheck="false" placeholder={info.default_cwd} /></label>
        <div class="row">
          <label><span class="muted">{t("Не довше, хв")}</span><input type="number" min="0" max={info.budget_max.minutes} step="1" bind:value={form.minutes} placeholder="—" /></label>
          <label><span class="muted">{t("Не більше кроків")}</span><input type="number" min="0" max={info.budget_max.steps} step="1" bind:value={form.steps} placeholder="—" /></label>
          <label><span class="muted">{t("Ліміт підписки до, %")}</span><input type="number" min="0" max="100" step="1" bind:value={form.limit} placeholder="—" /></label>
        </div>
        <p class={["muted", "hint", { warn: !(num(form.minutes) || num(form.steps)) }]}>{t("Потрібна межа часу або кроків. Перевищив — хід м'яко зупиняється, а у «Вхідних» з'являється запис.")}</p>
        {#if info.telegram}
          <label class="check"><input type="checkbox" bind:checked={form.telegram} disabled={!!info.telegram.error && !form.telegram} /><span>{t("Надіслати підсумок у мій Telegram")}</span></label>
          <p class="muted hint">{info.telegram.error || t("Початок відповіді агента прийде в приватний чат схвалень ({to}) і пройде через сервери Telegram.", { to: info.telegram.to })}</p>
        {/if}
        <div class="row">
          <Button kind="accent" busy={busy === "save"} disabled={bad || busy !== null} onclick={save}>{t("Зберегти")}</Button>
          <Button kind="ghost" onclick={() => (editing = null)}>{t("Скасувати")}</Button>
        </div>
      </div>
    {/if}
  </article>

  {#if info === null}
    <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
  {:else if !info.items.length && editing === null}
    <p class="muted empty">{t("Доручень ще немає. Наприклад: щоранку — що сталося за ніч; щопонеділка — переглянути оновлення й підготувати план.")}</p>
  {:else}
    {#each info.items as e (e.id)}
      <article class="card glass-2 rise item">
        <div class="head">
          <Dot state={e.paused ? "unknown" : e.last?.ok === false ? "warn" : "ok"} size="s" />
          <b>{e.title}</b>
          <span class="muted">· {when(e)}{e.paused ? " · " + t("на паузі") : ""}{e.running ? " · " + t("працює зараз") : ""}</span>
        </div>
        <p class="prompt selectable">{e.prompt}</p>
        <p class="muted meta num">
          {#if !e.paused && e.next}{t("наступний запуск: {t}", { t: stamp(e.next) })} · {/if}{t("останній: {t}", { t: last(e) })} · {t("бюджет: {b}", { b: budgetText(e.budget) })}{agents.length > 1 || (e.provider ?? "claude") !== agents[0]?.id ? " · " + (["claude", "codex"].includes(e.provider ?? "claude") ? cli(e.provider) : t("невідомий агент")) : ""}{e.model ? " · " + modelName(e.model, e.provider) : ""}{e.role ? " · " + (info.roles?.find((r) => r.id === e.role)?.title ?? t("невідома")) : ""}{e.by ? " · " + t("створив: {who}", { who: e.by }) : ""}
        </p>
        {#if e.telegram}<p class={["muted", "meta", { warn: !!e.telegram_last?.error }]}>{e.telegram_last?.error ? t("Підсумок не дійшов у Telegram: {why}", { why: e.telegram_last.error }) : t("Підсумок — ще й у Telegram")}</p>{/if}
        {#if e.allow?.length}
          <p class="muted meta allow">{t("Без запиту в кожному запуску:")}
            {#each e.allow as tool (tool)}
              <span class="chip num" title={tool}><span class="what">{toolName(tool)}</span>{#if canAct}<button aria-label={t("Зняти дозвіл на {tool}", { tool: ruleName(tool) })} title={t("Зняти дозвіл на {tool}", { tool: ruleName(tool) })} disabled={busy !== null}
                  onclick={() => act("forget:" + e.id + tool, { forget: { id: e.id, tool } }, t("Дозвіл знято: наступний запуск спитає."))}>×</button>{/if}</span>
            {/each}
          </p>
        {/if}
        <div class="row">
          {#if e.chat}<Button onclick={() => onchat(e.chat ?? "")}>{t("Відкрити розмову")}</Button>{/if}
          {#if canAct}
            <Button busy={busy === e.id} disabled={busy !== null || e.running} onclick={() => run(e)}>{t("Запустити зараз")}</Button>
            <Button kind="ghost" busy={busy === "pause:" + e.id} disabled={busy !== null} onclick={() => act("pause:" + e.id, { pause: { id: e.id, paused: !e.paused } })}>{e.paused ? t("Зняти з паузи") : t("Пауза")}</Button>
            <Button kind="ghost" disabled={busy !== null} onclick={() => edit(e)}>{t("Змінити")}</Button>
            <Button kind="ghost" disabled={busy !== null} onclick={() => remove(e)}>{t("Видалити")}</Button>
          {/if}
        </div>
      </article>
    {/each}
  {/if}
</div>

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />
{/if}

<style>
  .allow { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .chip { display: inline-flex; align-items: center; gap: 2px; padding: 1px var(--s2) 1px var(--s3); border-radius: 999px; background: var(--hover); color: var(--text); }
  .what { max-width: min(420px, 60vw); max-height: 4.6em; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
  .chip:has(.what) { border-radius: var(--r-s); }
  .chip button { border: 0; background: none; color: var(--muted); font: inherit; padding: 0 var(--s1); cursor: pointer; border-radius: 999px; min-width: 24px; min-height: 24px; }
  .chip button:hover:not(:disabled) { color: var(--text); background: var(--line); }
  .hint { margin: 0; font-size: var(--fs-s, 12px); }
  .form label.check { display: flex; align-items: center; gap: var(--s2); }
  .meta.warn { color: var(--warn); }
  .hint.warn { color: var(--warn); }
  .wrap { display: grid; gap: var(--s4); max-width: 920px; }
  .card { border-radius: var(--r-m); padding: var(--s4); display: grid; gap: var(--s3); }
  header { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4); flex-wrap: wrap; }
  header p { max-width: 640px; margin-top: 4px; }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .form { display: grid; gap: var(--s3); max-width: 640px; }
  .form label { display: grid; gap: 4px; font-size: var(--f-xs); flex: 1; min-width: 130px; }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: flex-end; }
  textarea { resize: vertical; min-height: 90px; font: inherit; }
  .head { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .prompt { white-space: pre-wrap; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .meta { font-size: var(--f-xs); }
  .empty { padding: var(--s5); text-align: center; }
</style>
