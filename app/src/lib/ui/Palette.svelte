<script lang="ts">
  // Палітра команд, Ctrl+K (AH-211): одне поле — розділи, дії реєстру, розмови й питання агентові.
  // Дія звідси йде тим самим шляхом, що й з кнопки: підтвердження показує сторінка.
  import { onMount } from "svelte";
  import { fade, scale } from "svelte/transition";
  import { chats as loadChats, core, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ChatMeta } from "$lib/types";
  import Icon from "./Icon.svelte";

  type Place = { id: string; page: string; title: string; under?: string; typed?: boolean };      // typed — лише під час набору: без нього перелік був би задовгий
  let { places, text = "", agents, canAct, onclose, onplace, onaction, onchat, onask }: {
    places: Place[]; text?: string; agents: boolean; canAct: boolean; onclose: () => void;
    onplace: (id: string) => void; onaction: (id: string) => void; onchat: (id: string) => void; onask: (text: string) => void;
  } = $props();

  type Row = { key: string; group: string; icon: string; title: string; note: string; risk?: string; off?: boolean; run: () => void };
  // svelte-ignore state_referenced_locally
  let q = $state(text);
  let at = $state(0);
  let list = $state<ChatMeta[]>([]);
  let trouble = $state("");
  let box = $state<HTMLElement>();
  const d = $derived(prefs.motion ? 140 : 0);

  const norm = (s: string) => s.toLowerCase().replace(/[’ʼ`‘]/g, "'").replace(/\s+/g, " ").trim();
  /** 0 — не підходить; далі: слова десь у тексті, слова з початку слів, початок назви, повний збіг. */
  function score(title: string, note: string, words: string[], whole: string): number {
    if (!words.length) return 1;
    const a = norm(title), all = a + " " + norm(note);
    if (!words.every((w) => all.includes(w))) return 0;
    if (a === whole) return 5;
    if (a.startsWith(whole)) return 4;
    const starts = (s: string) => words.every((w) => s.split(/[\s«»"(),.:·/-]+/).some((x) => x.startsWith(w)));
    return starts(a) ? 3 : words.every((w) => a.includes(w)) ? 2 : 1;
  }
  function pick(rows: Row[], limit: number): Row[] {
    const whole = norm(q), words = whole.split(" ").filter(Boolean);
    return rows.map((r, i) => ({ r, i, s: score(r.title, r.note, words, whole) })).filter((x) => x.s)
      .sort((x, y) => y.s - x.s || x.i - y.i).slice(0, limit).map((x) => x.r);
  }
  const rows = $derived.by<Row[]>(() => {
    const typed = !!q.trim();
    const go = pick(places.filter((p) => typed || !p.typed).map((p) => ({ key: "p:" + p.id, group: t("Перейти"), icon: p.page, title: p.title, note: p.under ?? "", run: () => onplace(p.id) })), typed ? 6 : 20);
    const acts = !canAct || !core.online ? [] : pick(Object.values(core.actions).map((a) => ({
      key: "a:" + a.id, group: t("Дії"), icon: "play", title: a.title, note: core.running[a.id] ? t("виконується") : a.target, risk: a.risk, off: !!core.running[a.id], run: () => onaction(a.id),
    })), typed ? 8 : 5);
    const talks = !agents ? [] : pick(list.map((c) => ({ key: "c:" + c.id, group: t("Розмови"), icon: "agents", title: c.title, note: "", run: () => onchat(c.id) })), typed ? 6 : 4);
    const ask: Row[] = typed && agents && core.online ? [{ key: "ask", group: t("Агент"), icon: "agents", title: t("Спитати агента: {text}", { text: q.trim() }), note: t("нова розмова"), run: () => onask(q.trim()) }] : [];
    return [...go, ...acts, ...talks, ...ask];
  });
  // Перелік міняється й сам (дія завершилась, розмови завантажились): вибір тримається рядка, а не номера.
  let chosen = $state("");
  // Одне слово, що ні з чим не збіглося, — радше описка, ніж питання: розмову з нього Enter сам не починає.
  const cur = $derived(chosen ? Math.max(0, rows.findIndex((r) => r.key === chosen)) : rows[0]?.key === "ask" && !q.trim().includes(" ") ? -1 : at);
  function move(to: number) {
    if (!rows.length) return;
    at = (to + rows.length) % rows.length;
    chosen = rows[at].key;
    queueMicrotask(() => box?.querySelector(`#pal-${at}`)?.scrollIntoView({ block: "nearest" }));
  }
  function run(r: Row | undefined) {
    if (!r || r.off) return;
    ran = true;
    if (r.key.startsWith("a:")) back?.focus({ preventScroll: true });   // дія може спитати підтвердження: після нього фокус вернеться туди, звідки прийшли
    onclose();
    r.run();
  }
  let back: HTMLElement | null = null;
  let ran = false;                   // щось обрано: фокус далі належить тому, що відкрилось, а не кнопці, звідки прийшли
  function key(e: KeyboardEvent) {
    if (e.isComposing) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onclose(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); move(cur + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(cur - 1); }
    else if (e.key === "Enter" && !e.repeat) { e.preventDefault(); run(rows[cur]); }
    else if (e.key === "Tab") e.preventDefault();             // фокус лишається в полі, рядки ходять стрілками
  }
  function modal(node: HTMLInputElement) {
    back = document.activeElement as HTMLElement | null;
    node.focus({ preventScroll: true });
    return () => { if (!ran && (!document.activeElement || document.activeElement === document.body || document.activeElement === node)) back?.focus?.({ preventScroll: true }); };
  }
  onMount(() => {
    if (agents && core.online) loadChats().then((i) => (list = [...i.chats].sort((a, b) => (b.last ?? 0) - (a.last ?? 0)))).catch((e) => (trouble = why(e, t("Ядро не відповіло."))));
  });
</script>

<div class="scrim" role="presentation" onclick={onclose} transition:fade={{ duration: d }}></div>
<div class="pal glass-3" role="dialog" aria-modal="true" aria-label={t("Палітра команд")} transition:scale={{ duration: d, start: 0.98 }}>
  <input {@attach modal} bind:value={q} oninput={() => { at = 0; chosen = ""; }} onkeydown={key} role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list"
         aria-activedescendant={rows[cur] ? `pal-${cur}` : undefined} aria-label={t("Палітра команд")} placeholder={agents ? t("Розділ, дія, розмова чи питання агентові") : t("Розділ або дія")}
         spellcheck="false" autocomplete="off" autocapitalize="off" enterkeyhint="go" maxlength="2000" />
  <button class="x" onclick={onclose} tabindex="-1" aria-label={t("Закрити")}>×</button>
  <div class="list" id="pal-list" role="listbox" aria-label={t("Знайдене")} bind:this={box}>
    {#each rows as r, i (r.key)}
      {#if i === 0 || rows[i - 1].group !== r.group}<p class="muted" role="presentation">{r.group}</p>{/if}
      <!-- svelte-ignore a11y_click_events_have_key_events -->
      <div class={["row", { on: i === cur, off: r.off }]} id={`pal-${i}`} role="option" tabindex="-1" aria-selected={i === cur} aria-disabled={r.off} onmousedown={(e) => e.preventDefault()} onclick={() => run(r)}>
        <Icon name={r.icon} size={16} />
        <span class="title">{r.title}</span>
        {#if r.risk === "dangerous"}<b>{t("небезпечна")}</b>{/if}
        {#if r.note}<small class="muted">{r.note}</small>{/if}
      </div>
    {:else}
      <p class="muted none">{t("Нічого не знайдено.")}</p>
    {/each}
    {#if trouble}<p class="muted none">{t("Розмови не завантажились: {why}", { why: trouble })}</p>{/if}
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 34; background: var(--scrim); }
  .pal {
    position: fixed; z-index: 35; top: 12vh; left: 0; right: 0; margin: 0 auto; width: min(620px, calc(100vw - 32px)); max-height: 70dvh;
    display: flex; flex-direction: column; border-radius: var(--r-l); overflow: hidden; background: rgb(var(--surface) / 0.98);
  }
  input { border: 0; outline: none; background: none; padding: var(--s4) var(--s5); font-size: var(--f-m); border-bottom: 1px solid var(--line); user-select: text; -webkit-user-select: text; }
  .x { display: none; position: absolute; top: 6px; right: 6px; width: 44px; height: 44px; border: 0; border-radius: 50%; background: none; color: var(--muted); font-size: 22px; line-height: 1; }
  .list { overflow-y: auto; overscroll-behavior: contain; padding: var(--s2); }
  .list p { font-size: var(--f-s); padding: var(--s2) var(--s3) var(--s1); }
  .list p.none { padding: var(--s3); }
  .row { display: flex; align-items: center; gap: var(--s3); min-height: 36px; padding: var(--s1) var(--s3); border-radius: var(--r-s); cursor: pointer; }
  .row:hover { background: var(--hover); }
  .row.on { background: var(--accent-soft, var(--hover)); box-shadow: inset 0 0 0 1px var(--line); }
  .row.off { opacity: 0.55; cursor: default; }
  .title { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  small { margin-left: auto; flex: 0 1 auto; min-width: 0; max-width: 45%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  b { font-size: var(--f-s); font-weight: 600; color: var(--crit); flex: none; }
  @media (max-width: 760px) {
    .pal { top: var(--s2); width: calc(100vw - 16px); max-height: calc(100dvh - 16px); }
    .x { display: block; }
    input { padding-right: 52px; text-overflow: ellipsis; }
    .row { min-height: 44px; }
  }
</style>
