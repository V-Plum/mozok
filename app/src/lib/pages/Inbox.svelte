<script lang="ts">
  // Вхідна скринька (AH-209): усе, що чекає на людину, в одному місці. Список збирає ядро (state.inbox).
  import { chatPost, core, isWeb, unknownDone, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { InboxItem } from "$lib/types";
  import { actionName } from "$lib/journalNames";
  import { budgetWhy } from "$lib/budget";
  import Approvals from "$lib/pages/Approvals.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  let { toast, onchat, onoverview, onboard, onask, asking = "" }: {
    toast: (ok: boolean, text: string) => void; onchat: (id: string) => void; onoverview: () => void; onboard: () => void;
    onask?: (kind: "alert", id: string) => void; asking?: string;       // «Спитати агента про це» (AH-212)
  } = $props();

  const items = $derived(core.state?.inbox ?? []);
  const blocking = $derived(items.filter((i) => i.kind === "approval" || i.kind === "ask"));
  const news = $derived(items.filter((i) => i.kind === "done" || i.kind === "failed"));
  const board = $derived(items.filter((i) => i.kind === "board")); // питання агентів і пропозиції з дошки доручень (AH-234)
  const alerts = $derived(items.filter((i) => i.kind === "alert"));
  const unknown = $derived(items.filter((i) => i.kind === "unknown")); // дія, чий підсумок ніхто не бачив (AH-270)
  const canAct = $derived(!isWeb || core.web.can_act);
  const full = $derived(!isWeb || core.web.level === "full"); // розмова з агентом — лише повний рівень

  function when(ts: number | undefined): string {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const day = d.toDateString() === new Date().toDateString() ? "" : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", ";
    return day + d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  }
  async function checked(id: string) {
    try {
      await unknownDone(id.slice(8));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    }
  }
  async function read(list: InboxItem[]) {
    try {
      await Promise.all(list.filter((i) => i.chat && i.seq).map((i) => chatPost(i.chat!, { seen: i.seq })));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    }
  }
</script>

{#if !items.length}
  <article class="card glass-2 rise empty">
    <h3>{t("Нічого не чекає на вас")}</h3>
    <p class="muted">{t("Тут з'являються запити агентів на дозвіл, завершені ходи розмов, яких ви ще не бачили, дії з невідомим підсумком і проблеми в домі.")}</p>
  </article>
{/if}

{#if blocking.length}
  <h4 class="rise">{t("Чекає на ваше рішення")} <span class="muted num">{blocking.length}</span></h4>
  <Approvals {toast} inline {onchat} />
{/if}

{#if unknown.length}
  <div class="head rise"><h4>{t("Підсумок невідомий")} <span class="muted num">{unknown.length}</span></h4></div>
  <article class="card glass-2 rise">
    <ul>
      {#each unknown as i (i.id)}
        <li>
          <Dot state="warn" size="s" />
          <div class="it">
            <span><b>{actionName(i.action ?? "", core.actions[i.action ?? ""]?.title)}</b> <span class="muted num">· {when(i.since)}</span></span>
            <span class="muted selectable">{i.detail}</span>
          </div>
          {#if canAct}<Button onclick={() => checked(i.id)}>{t("Перевірено")}</Button>{/if}
        </li>
      {/each}
    </ul>
  </article>
{/if}

{#if board.length}
  <div class="head rise">
    <h4>{t("Дошка доручень")} <span class="muted num">{board.length}</span></h4>
    <Button kind="ghost" onclick={onboard}>{t("До дошки")}</Button>
  </div>
  <article class="card glass-2 rise">
    <ul>
      {#each board as i (i.id)}
        <li>
          <Dot state={i.ask ? "warn" : "unknown"} size="s" />
          <div class="it">
            <span><b>{i.name}</b> · {i.ask ? t("питає {who}", { who: i.who ?? "" }) : t("пропонує агент {who}", { who: i.who ?? "" })} <span class="muted num">· {when(i.since)}</span></span>
            {#if i.body}<span class="muted selectable body">{i.body}</span>{/if}
          </div>
          <Button onclick={onboard}>{i.ask ? t("Відповісти") : t("Переглянути")}</Button>
        </li>
      {/each}
    </ul>
  </article>
{/if}

{#if news.length}
  <div class="head rise">
    <h4>{t("Агенти закінчили")} <span class="muted num">{news.length}</span></h4>
    {#if canAct && news.length > 1}<Button kind="ghost" onclick={() => read(news)}>{t("Позначити все прочитаним")}</Button>{/if}
  </div>
  <article class="card glass-2 rise">
    <ul>
      {#each news as i (i.id)}
        <li>
          <Dot state={i.kind === "failed" || i.budget ? "warn" : "ok"} size="s" />
          <div class="it">
            <span><b>{i.name}</b> · {i.budget ? t("зупинено за бюджетом") : i.kind === "failed" ? t("хід завершився з помилкою") : t("хід завершено")} <span class="muted num">· {when(i.since)}</span></span>
            {#if i.budget}<span class="muted body">{budgetWhy(i.budget)}</span>{/if}
            {#if i.body}<span class="muted selectable body">{i.body}</span>{/if}
          </div>
          {#if canAct}<Button kind="ghost" onclick={() => read([i])}>{t("Прочитано")}</Button>{/if}
          <Button onclick={() => onchat(i.chat ?? "")}>{t("Відкрити")}</Button>
        </li>
      {/each}
    </ul>
  </article>
{/if}

{#if alerts.length}
  <div class="head rise">
    <h4>{t("Проблеми в домі")} <span class="muted num">{alerts.length}</span></h4>
    <Button kind="ghost" onclick={onoverview}>{t("До огляду")}</Button>
  </div>
  <article class="card glass-2 rise">
    <ul>
      {#each alerts as i (i.id)}
        <li>
          <Dot state={i.state ?? "warn"} size="s" />
          <div class="it">
            <span class="selectable">{i.title}</span>
            {#if i.detail}<span class="muted num">{i.detail}</span>{/if}
          </div>
          {#if onask && full}<Button kind="ghost" busy={asking === "alert:" + i.id.slice(6)} disabled={!!asking} onclick={() => onask("alert", i.id.slice(6))}>{t("Спитати агента")}</Button>{/if}
        </li>
      {/each}
    </ul>
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); overflow: hidden; }
  .empty { padding: var(--s6); display: grid; gap: var(--s2); justify-items: start; }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  h4 { margin: var(--s2) 0 0; font-size: var(--f-s); font-weight: 600; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); min-height: 32px; }
  .head h4 { margin: 0; }
  ul { list-style: none; margin: 0; padding: var(--s1) var(--s4); }
  li { display: flex; align-items: center; gap: var(--s3); padding: var(--s3) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .it { flex: 1; display: grid; gap: 2px; min-width: 0; }
  .body { font-size: var(--f-xs); display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
  @media (max-width: 760px) { li { flex-wrap: wrap; justify-content: flex-end; } .it { flex: 1 1 calc(100% - 40px); } }
</style>
