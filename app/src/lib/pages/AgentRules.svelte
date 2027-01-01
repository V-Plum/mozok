<script lang="ts">
  // Налаштування → сталі дозволи агентам (AH-168): дії, які агенти виконують без запиту.
  import { onMount } from "svelte";
  import { acceptRules, approvalRulesInfo, core, isWeb, revokeRule, ruleErrands, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { ApprovalRule } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let rules = $state<ApprovalRule[] | null>(null);
  let changed = $state(false); // файл дозволів змінено не через Mozok: жоден не діє (AH-287)
  let busy = $state<string | null>(null);
  const canAct = $derived(!isWeb || core.web.level === "full"); // розмови й термінал агентів — лише повний рівень (AH-257)

  let failed = $state(false);
  async function load() {
    try {
      const got = await approvalRulesInfo();
      failed = false;
      rules = got.rules;
      changed = !!got.rules_changed;
    } catch {
      rules = null;
      failed = true;
    }
  }
  onMount(load);
  $effect(() => { if (core.online && failed) load(); });      // ядро повернулось, а перелік так і не прочитано
  async function seen() {
    busy = "seen";
    try {
      const got = await acceptRules();
      rules = got.rules;
      changed = !!got.rules_changed;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = null;
    }
  }
  // Дозвіл дають рішенням на картці запиту: коли запит зник зі стану, перелік перечитується.
  let count = 0;
  $effect(() => {
    const n = core.state?.approvals?.length ?? 0;
    if (n < count) load();
    count = n;
  });

  const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  // Тимчасовий дозвіл зникає сам: перелік перечитується, коли спливає найближчий термін.
  $effect(() => {
    const next = Math.min(...(rules ?? []).filter((r) => r.until).map((r) => r.until!));
    if (!Number.isFinite(next)) return;
    // Годинник пристрою може поспішати проти ядра: не частіше ніж раз на 20 с.
    const timer = setTimeout(load, Math.max(20000, next * 1000 - Date.now() + 1500));
    return () => clearTimeout(timer);
  });
  function day(ts: number): string {
    return new Date(ts * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" });
  }
  async function errands(r: ApprovalRule, on: boolean) {
    busy = r.key;
    try {
      rules = await ruleErrands(r.key, on);
    } catch (e) {
      toast(false, why(e, t("Не вдалося змінити дозвіл: ядро не відповіло.")));
      await load();
    } finally {
      busy = null;
    }
  }
  async function revoke(r: ApprovalRule) {
    busy = r.key;
    try {
      rules = await revokeRule(r.key);
      toast(true, t("Дозвіл відкликано. Агенти знову питатимуть."));
    } catch (e) {
      toast(false, why(e, t("Не вдалося відкликати дозвіл: ядро не відповіло.")));
    } finally {
      busy = null;
    }
  }
</script>

<article class="card glass-2 rise form" style:--i={4}>
  <h3>{t("Дозволи агентам")}</h3>
  <p class="muted">{t("Дії, які агенти виконують без запиту. Дозвіл з'являється, коли на картці запиту ви натискаєте «Завжди дозволяти» або «На годину».")}
    {t("У дорученнях, які агент виконує без вас, дозвіл діє, лише якщо ви це окремо позначили.")}</p>
  {#if changed}
    <p class="changed">{t("Файл дозволів змінено не через Mozok (або відновлено зі старої копії), тому жоден сталий дозвіл не діє: агенти знову питають про кожну дію. Потрібні дозволи дайте заново, коли агент попросить.")}
      {#if canAct}<Button kind="ghost" busy={busy === "seen"} disabled={busy !== null} onclick={seen}>{t("Переглянуто, сховати позначку")}</Button>{/if}</p>
  {/if}
  {#if rules && rules.length}
    {#each rules as r (r.key)}
      <div class="field">
        <span>{r.title}{r.target ? `: ${r.target}` : ""} <span class="muted num">· {r.until ? t("тимчасово, до {t}", { t: clock(r.until) }) : t("з {d}", { d: day(r.created) })}</span></span>
        {#if canAct}
          <span class="acts">
            <label class="tick" title={t("Доручення агент виконує без вас. Позначте, якщо цю дію він може робити й тоді; інакше в дорученні він попросить дозволу й чекатиме.")}>
              <input type="checkbox" checked={!!r.errands} disabled={busy !== null} onchange={(e) => errands(r, e.currentTarget.checked)} />
              {t("і в дорученнях")}
            </label>
            <Button busy={busy === r.key} disabled={busy !== null} onclick={() => revoke(r)}>{t("Відкликати")}</Button>
          </span>
        {:else if r.errands}<span class="muted">{t("і в дорученнях")}</span>{/if}
      </div>
    {/each}
  {:else if rules}
    <p class="muted">{t("Сталих дозволів немає: кожну дію з підтвердженням агенти просять окремо.")}</p>
  {/if}
</article>

<style>
  .changed { color: var(--crit); }
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .acts { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .tick { display: inline-flex; align-items: center; gap: var(--s1); font-size: var(--f-s); color: var(--muted); cursor: pointer; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
</style>
