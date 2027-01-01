<script lang="ts">
  // Перенесення на інший комп'ютер (AH-218): у налаштуваннях — зберегти файл, у майстрі на новому місці — відкрити.
  import { profileCancel, profileExport, profileImport, profileOpen, shutdownCore, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { allows } from "$lib/roles/words";
  import type { OwnRole, RoleWords } from "$lib/roles/types";
  import type { ProfileSummary } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  // moving — профіль уже прийнято, але ядро ще не перезапустилось: він чекає
  let { toast, bring = false, moving = false, cancelled = false }: { toast: (ok: boolean, text: string) => void; bring?: boolean; moving?: boolean; cancelled?: boolean } = $props();

  const MIN = 10, MAX = 32 * 1024 * 1024;
  let open = $state(false);
  let password = $state("");
  let again = $state("");
  let busy = $state(false);
  let error = $state("");
  let file = $state<{ name: string; data: string } | null>(null);
  let found = $state<ProfileSummary | null>(null);
  let done = $state(false);
  let undoing = $state(false);     // скасовано вже розпочате перенесення: усе повертає перезапуск
  let closed = $state(false);      // Mozok на старому комп'ютері закрито
  let rules = $state(false);       // прийняти сталі дозволи агентів
  let saved = $state<ProfileSummary | null>(null);

  function reset() {
    open = false;
    password = again = error = "";
    file = found = null;
    closed = rules = false;
  }
  const b64 = (f: File) => new Promise<string>((ok, no) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",", 2)[1] ?? "");
    r.onerror = () => no(r.error);
    r.readAsDataURL(f);
  });
  async function pick(e: Event) {
    const f = (e.currentTarget as HTMLInputElement).files?.[0];
    error = "";
    file = found = null;
    if (!f) return;
    if (f.size > MAX) { error = t("Це не файл профілю Mozok."); return; }
    try { file = { name: f.name, data: await b64(f) }; } catch { error = t("Файл не читається."); }
  }
  async function guard(fn: () => Promise<void>) {
    if (busy) return;
    busy = true;
    error = "";
    try { await fn(); } catch (e) { error = why(e, t("Ядро не відповіло.")); } finally { busy = false; }
  }
  const save = () => guard(async () => {
    if (password !== again) { error = t("Паролі не збігаються."); return; }
    const r = await profileExport(password);
    const bytes = Uint8Array.from(atob(r.data), (c) => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: r.name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    reset();
    saved = r.summary;
    toast(true, t("Профіль збережено у теку завантажень: {name}", { name: r.name }));
  });
  const look = () => guard(async () => { found = (await profileOpen(file!.data, password)).summary; });
  const accept = () => guard(async () => {
    await profileImport(file!.data, password, rules);
    reset();
    done = true;
    await shutdownCore(false);
  });
  const restart = () => guard(async () => { done = true; await shutdownCore(false); });
  const cancel = () => guard(async () => {
    if ((await profileCancel()).restart) { undoing = done = true; await shutdownCore(false); return; }
    done = false;
    toast(true, t("Перенесення скасовано."));
  });
  /** Роль чужого файла показуємо цілком: вона вирішує, що агент зможе. */
  function role(r: OwnRole, w: RoleWords): string[] {
    return [`${r.title} → ${allows(r, w)}${r.ask ? " · " + t("питає про кожну зміну") : ""}`, ...(r.note ? [r.note] : []), ...(r.text ? [t("Вказівки: {x}", { x: r.text })] : [])];
  }
  function rows(s: ProfileSummary): [string, string[]][] {
    const all: [string, string | string[]][] = [
      ["Home Assistant", s.home], [t("Роутери"), s.routers], [t("Копії"), s.backups], [t("Завдання"), s.jobs], [t("Доручення"), s.errands],
      [t("Власні ролі агентів"), s.own_roles.flatMap((r) => role(r, s.role_words!))], [t("Доручення, яким треба вибрати роль"), s.homeless],
      [t("Сталі дозволи агентів"), s.rules], [t("З них діють і в дорученнях, без людини поруч"), s.errand_rules], [t("Плагіни"), s.plugins], [t("Захищено від агентів"), s.protected ? String(s.protected) : ""],
      [t("Завдання, які агенти запускають без запиту"), s.free_jobs],
      [t("Дозволи доручень"), s.errand_allow === "run" ? t("Лише в цьому запуску") : s.errand_allow === "errand" ? t("У всіх запусках доручення") : ""],
      ["MQTT", s.mqtt], [t("Вимкнені перевірки"), s.checks], [t("Мережа: пристрої, чиї обриви не вважаються проблемою"), s.ignored],
      [t("Нагляд, вимкнений у файлі"), s.muted.map((k) => ({ watchdog: t("вартовий"), notify: t("сповіщення вартового"), incidents: t("інциденти") })[k] ?? k)], [t("Голос"), s.voice],
      [t("Сповіщення"), s.telegram ? "Telegram" + (s.chat ? " → " + s.chat : "") : ""], [t("Ключі й паролі"), s.secrets ? String(s.secrets) : ""],
    ];
    return all.map(([k, v]): [string, string[]] => [k, Array.isArray(v) ? v : v ? [v] : []]).filter(([, v]) => v.length);
  }
</script>

{#snippet list(s: ProfileSummary)}
  <dl>{#each rows(s) as [k, v] (k)}<dt class="muted">{k}</dt><dd class="selectable">{#each v as line, i (i)}<div>{line}</div>{/each}</dd>{/each}</dl>
{/snippet}

<article class="card glass-2 rise form">
  <div class="field">
    <div class="it">
      <h3>{bring ? t("Є профіль з іншого комп'ютера?") : t("Перенести на інший комп'ютер")}</h3>
      <span class="muted">{bring
        ? t("Відкрийте файл, збережений там у налаштуваннях: під'єднання, копії, завдання й дозволи з'являться тут.")
        : t("Один файл під паролем: під'єднання й ключі, копії, завдання, доручення, дозволи, плагіни. Відкрийте його в майстрі на новому комп'ютері.")}</span>
    </div>
    {#if !open && !done && !moving}<Button onclick={() => (open = true)}>{bring ? t("Відкрити файл…") : t("Зберегти профіль…")}</Button>{/if}
  </div>
  {#if moving && (!done || error)}
    <p role="status">{cancelled || undoing ? t("Перенесення скасовано. Щоб повернути все, як було, перезапустіть Mozok.") : t("Профіль прийнято, він почне діяти після перезапуску Mozok. Доти нічого тут не налаштовуйте.")}</p>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <div class="row">
      <div class="grow"></div>
      {#if !cancelled && !undoing}<Button disabled={busy} onclick={cancel}>{t("Скасувати перенесення")}</Button>{/if}
      <Button kind="accent" {busy} onclick={restart}>{t("Перезапустити зараз")}</Button>
    </div>
  {:else if done}
    <p role="status">{undoing || cancelled ? t("Перенесення скасовано. Mozok перезапускається й повертає все, як було.") : t("Профіль прийнято. Mozok перезапускається, це кілька секунд.")}</p>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
  {:else if open}
    <form onsubmit={(e) => { e.preventDefault(); if (!bring) save(); else if (found) accept(); else look(); }}>
      {#if !found}
        {#if bring}
          <label class="field"><span>{t("Файл")}</span><input type="file" accept=".mozok" onchange={pick} /></label>
        {/if}
        <label class="field"><span>{t("Пароль файла")}</span>
          <input type="password" bind:value={password} autocomplete={bring ? "off" : "new-password"} /></label>
        {#if !bring}
          <label class="field"><span>{t("Ще раз")}</span><input type="password" bind:value={again} autocomplete="new-password" /></label>
          <p class="muted">{t("Щонайменше 10 символів. Mozok його не зберігає: забудете — файл уже не відкрити. З паролем файл дає доступ до вашого дому, тож не передавайте його нікому.")}</p>
          <p class="muted">{t("Не переноситься: журнал та історія, розмови, під'єднані пристрої, помічник у Telegram, власні скіли, дані плагінів і тека дому. Що саме стояло на паузі, теж не запам'ятовується.")}</p>
        {/if}
      {:else}
        {@render list(found)}
        <p class="muted">{t("Приймайте лише власний профіль: у ньому є команди й дозволи агентам.")}</p>
        <p class="muted">{t("Завдання, копії й доручення стоятимуть на паузі, плагіни будуть вимкнені. Закрийте Mozok на старому комп'ютері, перевірте теки й увімкніть потрібне.")}</p>
        {#if found.rules.length || found.free_jobs.length}<label class="pick"><input type="checkbox" bind:checked={rules} /> <span>{t("Перенести й сталі дозволи: ці дії й завдання агенти виконуватимуть без запиту")}</span></label>{/if}
        <label class="pick"><input type="checkbox" bind:checked={closed} /> <span>{t("Mozok на старому комп'ютері закрито. Разом вони надсилали б ті самі сповіщення двічі й заважали один одному")}</span></label>
      {/if}
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <div class="row">
        <div class="grow"></div>
        <Button disabled={busy} onclick={reset}>{t("Скасувати")}</Button>
        {#if !bring}<Button kind="accent" {busy} disabled={password.length < MIN || !again}>{t("Зберегти файл")}</Button>
        {:else if found}<Button kind="accent" {busy} disabled={!closed}>{t("Перенести сюди")}</Button>
        {:else}<Button kind="accent" {busy} disabled={!file || !password}>{t("Показати, що всередині")}</Button>{/if}
      </div>
    </form>
  {:else if saved}
    <p>{t("У файлі:")}</p>
    {@render list(saved)}
  {/if}
</article>

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); }
  .form, form { display: grid; gap: var(--s3); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .it { flex: 1 1 240px; min-width: 0; display: grid; }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .grow { flex: 1; }
  .pick { display: flex; gap: var(--s2); align-items: baseline; }
  .error { color: var(--crit); }
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--s1) var(--s4); }
  dd { margin: 0; overflow-wrap: anywhere; white-space: pre-line; }
  input[type="password"] {
    width: min(340px, 100%); min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
  }
  input[type="password"]:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
</style>
