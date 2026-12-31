<script lang="ts">
  // Зміни автоматизацій, скриптів і сцен Home Assistant (AH-205) і прохання про нову автоматизацію словами (AH-233).
  import { onMount } from "svelte";
  import { chatAbout, core, haChange, haChanges, haRestore, isWeb, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { HaChangeDetail, HaChangesInfo, HaChangeRow } from "$lib/types";
  import Button from "./Button.svelte";
  import Dialog from "./Dialog.svelte";

  let { toast, canAsk, onchat }: { toast: (ok: boolean, text: string) => void; canAsk: boolean; onchat: (id: string) => void } = $props();
  let info = $state<HaChangesInfo | null>(null);
  let open = $state("");
  let one = $state<HaChangeDetail | null>(null);
  let problem = $state("");
  let undoing = $state(false); // показано, що зробить повернення
  let ask = $state<HaChangeRow | null>(null);
  let busy = $state(false);
  let all = $state(false);
  let wish = $state<string | null>(null);
  const canAct = $derived(!isWeb || !!core.web.can_act);
  const rows = $derived((info?.items ?? []).slice(0, all ? undefined : 8));

  const KIND: Record<string, () => string> = { automation: () => t("автоматизація"), script: () => t("скрипт"), scene: () => t("сцена") };
  const WHAT: Record<string, () => string> = { created: () => t("створено"), changed: () => t("змінено"), deleted: () => t("видалено") };
  const stamp = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  function who(r: HaChangeRow): string {
    if (!r.who) return t("поза Mozok");
    if (r.who.startsWith("mcp:")) return t("агент {name}", { name: r.who.slice(4) });
    return r.who === "ui" ? t("власник у Mozok") : r.who.replace(/^web:/, "");
  }

  async function load() {
    try {
      info = await haChanges();
    } catch {
      /* ядро старішої версії або пристрій лише для перегляду: картки немає */
    }
  }
  async function show(r: HaChangeRow) {
    if (open === r.id) { open = ""; return; }
    open = r.id;
    await fetchOne(r.id);
  }
  async function fetchOne(id: string) {
    one = null; problem = ""; undoing = false;
    try {
      const got = await haChange(id);
      if (open === id) one = got;
    } catch (e) {
      if (open === id) problem = why(e, t("Ядро не відповіло."));
    }
  }
  async function restore() {
    const r = ask, base = one?.undo?.base;
    ask = null;
    if (!r || base === undefined) return;
    busy = true;
    try {
      const got = await haRestore(r.id, base);
      info = got;
      open = "";
      toast(true, got.result);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      await fetchOne(r.id);
    } finally {
      busy = false;
    }
  }
  async function start() {
    const text = (wish ?? "").trim();
    if (!text) return;
    busy = true;
    try {
      const { opened } = await chatAbout("automation", text);
      wish = null;
      onchat(opened);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  onMount(() => {
    load();
    const id = setInterval(load, 60000);
    return () => clearInterval(id);
  });
</script>

{#snippet text(lines: string[], more: number)}
  <div class="diff selectable">
    {#each lines as l, i (i)}<div class={l === "@@" ? "gap" : l[0] === "+" ? "add" : l[0] === "-" ? "del" : ""}>{l === "@@" ? "⋯" : l || " "}</div>{/each}
    {#if more}<div class="gap">{t("і ще {n}", { n: more })}</div>{/if}
  </div>
{/snippet}

{#if info?.ready || (info && canAsk)}
  <article class="card glass-2 rise">
    <div class="head">
      <h3>{t("Зміни в Home Assistant")}</h3>
      {#if canAsk && wish === null}<Button onclick={() => (wish = "")}>{t("Нова автоматизація")}</Button>{/if}
    </div>
    {#if wish !== null}
      <label class="wish"><span>{t("Що дім має робити сам?")}</span>
        <textarea rows="3" maxlength="1500" bind:value={wish} placeholder={t("Наприклад: якщо вночі хтось виходить у коридор, вмикати там світло на 10 % і гасити через дві хвилини.")}></textarea></label>
      <p class="muted note">{t("Агент знайде потрібні пристрої, перевірить чернетку на історії вашого дому й покаже її. Запише лише після вашого «так».")}</p>
      <div class="row end"><Button kind="ghost" onclick={() => (wish = null)}>{t("Скасувати")}</Button><Button {busy} disabled={!wish.trim()} onclick={start}>{t("Почати розмову")}</Button></div>
    {/if}
    {#if info.error}<p class="note">{t("Остання звірка не вдалася: {e}", { e: info.error })}</p>{/if}
    {#if !info.ready}
      <p class="muted">{t("Mozok ще не прочитав автоматизації Home Assistant.")}</p>
    {:else if !rows.length}
      <p class="muted">{t("Змін немає з {t}, відколи Mozok стежить за автоматизаціями, скриптами й сценами.", { t: info.since ? stamp(info.since) : "—" })}</p>
    {:else}
      <ul>
        {#each rows as r (r.id)}
          <li>
            <button class="line" aria-expanded={open === r.id} onclick={() => show(r)}>
              <span class="it"><b>{r.name}</b><span class="muted">{KIND[r.kind]?.() ?? r.kind} · {WHAT[r.what]?.() ?? r.what} · {who(r)}</span></span>
              <span class="muted num" title={r.after_ts ? t("між {a} і {b}", { a: stamp(r.after_ts), b: stamp(r.ts) }) : ""}>{stamp(r.ts)}</span>
            </button>
            {#if open === r.id}
              <div class="more">
                {#if problem}<p class="muted">{problem}</p>
                {:else if !one}<p class="muted">{t("Завантажую…")}</p>
                {:else}
                  {#if one.parts?.length}<p>{t("Змінено поля: {list}", { list: one.parts.join(", ") })}</p>{/if}
                  {#if one.lines.length}{@render text(one.lines, one.more)}{/if}
                  {#if one.why}<p class="muted note">{one.why}</p>{/if}
                  {#if one.undo && canAct}
                    {#if !undoing}
                      <div class="row end"><Button kind="ghost" onclick={() => (undoing = true)}>{t("Повернути як було…")}</Button></div>
                    {:else}
                      <p class="note">{one.undo.delete ? t("Повернення видалить її: до цієї зміни її не було.") : t("Ось що зміниться в чинному тексті:")}{one.undo.later ? " " + t("Увага: після цієї зміни були новіші, їх теж буде скасовано.") : ""}</p>
                      {@render text(one.undo.lines, one.undo.more)}
                      <div class="row end"><Button kind="ghost" onclick={() => (undoing = false)}>{t("Скасувати")}</Button><Button {busy} onclick={() => (ask = r)}>{one.undo.delete ? t("Видалити") : t("Повернути")}</Button></div>
                    {/if}
                  {/if}
                {/if}
              </div>
            {/if}
          </li>
        {/each}
      </ul>
      {#if info.items.length > 8}<button class="link" aria-expanded={all} onclick={() => (all = !all)}>{all ? t("Показати менше") : t("Показати всі ({n})", { n: info.items.length })}</button>{/if}
      <p class="muted note">{t("Mozok звіряє тексти раз на десять хвилин. Хто саме змінив їх поза Mozok, Home Assistant не повідомляє.")}{info.at ? " " + t("Востаннє звірено {t}.", { t: stamp(info.at) }) : ""}</p>
    {/if}
  </article>
{/if}

{#if ask && one?.undo}
  <Dialog action={{ id: "ha.restore", title: one.undo.delete ? t("Видалити з Home Assistant") : t("Повернути попередній текст"), summary: t("Mozok збереже чинну версію, запише попередню й перевірить, що Home Assistant її завантажив; якщо ні — спробує повернути все, як зараз."), risk: "confirm", target: ask.name, running: false }}
          onconfirm={restore} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { display: grid; gap: var(--s3); padding: var(--s4); border-radius: var(--r-m); min-width: 0; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  p { margin: 0; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; min-width: 0; }
  li { min-width: 0; }
  .line { display: flex; align-items: baseline; gap: var(--s3); width: 100%; min-height: 40px; padding: var(--s2); border: 0; border-radius: var(--r-s); background: none; color: inherit; text-align: left; }
  .line:hover { background: var(--hover); }
  .it { flex: 1; min-width: 0; display: grid; }
  .it > * { overflow-wrap: anywhere; }
  .it .muted, .num { font-size: var(--f-xs); }
  .more { display: grid; gap: var(--s2); padding: 0 var(--s2) var(--s3); min-width: 0; }
  .diff { font-family: var(--mono, monospace); font-size: var(--f-xs); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 360px; overflow-y: auto; padding: var(--s2) var(--s3); border-radius: var(--r-s); background: var(--hover); }
  .add { color: var(--ok); }
  .del { color: var(--crit); }
  .gap { color: var(--muted); }
  .note { font-size: var(--f-xs); }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .end { justify-content: flex-end; }
  .wish { display: grid; gap: var(--s2); }
  textarea { width: 100%; resize: vertical; font: inherit; color: inherit; padding: var(--s2) var(--s3); border: 1px solid var(--line); border-radius: var(--r-s); background: var(--hover); }
  .link { justify-self: start; border: 0; background: none; padding: var(--s1) 0; color: var(--accent); min-height: 32px; }
  @media (max-width: 760px) { .line { min-height: 48px; } }
</style>
