<script lang="ts">
  // Поле повідомлення агентові: вкладення, згадки через @, команди через «/», надсилання й зупинка ходу.
  import { tick } from "svelte";
  import { mentions } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { phone, touch } from "$lib/phone.svelte";
  import type { MentionItem } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import { mentionKind, sizeOf, type Att } from "./names";

  // Чернетка й вкладення живуть у сторінці: лишаються, коли відкривають форму нової розмови.
  let { active, busy, sending, stopping, commands, draft = $bindable(), atts = $bindable(), input = $bindable(), toast, post, onsend }: {
    active: string | null; busy: boolean; sending: boolean; stopping: boolean; commands: string[] | undefined;
    draft: string; atts: Att[]; input: HTMLTextAreaElement | null; toast: (ok: boolean, text: string) => void;
    post: (body: Record<string, unknown>) => Promise<boolean>; onsend: () => Promise<void>;
  } = $props();

  function go() {
    if ((!draft.trim() && !atts.length) || !active || sending) return;    // агент зайнятий — повідомлення стане в чергу
    mentionClose();
    onsend();
  }
  let picker = $state<HTMLInputElement | null>(null);
  let dragging = $state(false);
  const MAX_FILE = 20 * 2 ** 20;
  async function addFiles(list: Iterable<File>) {
    for (const f of list) {
      if (atts.length >= 10) { toast(false, t("Щонайбільше 10 вкладень на повідомлення.")); break; }
      if (f.size > MAX_FILE) { toast(false, t("Файл «{n}» більший за 20 МБ.", { n: f.name })); continue; }
      if (!f.size) continue;
      const bytes = new Uint8Array(await f.arrayBuffer());
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      const name = f.name || t("вставлене зображення") + "." + (f.type.split("/")[1] || "png");
      atts.push({ name, type: f.type, data: btoa(bin), bytes: f.size, url: f.type.startsWith("image/") ? URL.createObjectURL(f) : "" });
    }
  }
  function dropAtt(i: number) {
    if (atts[i].url) URL.revokeObjectURL(atts[i].url);
    atts.splice(i, 1);
  }
  function pasted(e: ClipboardEvent) {
    const files = [...(e.clipboardData?.files ?? [])];
    if (!files.length) return;            // звичайний текст вставляється як завжди
    e.preventDefault();
    addFiles(files);
  }
  function dropped(e: DragEvent) {
    e.preventDefault();
    dragging = false;
    if (e.dataTransfer?.files.length) addFiles([...e.dataTransfer.files]);
  }
  $effect(() => { void active; mentionClose(); });      // підказка згадок належить розмові, де її набирали
  // Згадки через @ (AH-226): підказка під час набору; у текст іде точний ідентифікатор — id сутності чи шлях файла.
  let mention = $state<{ at: number; q: string; items: MentionItem[]; sel: number; moved: boolean } | null>(null);
  let mentionSeq = 0, mentionTimer: ReturnType<typeof setTimeout> | undefined, mentionBlur: ReturnType<typeof setTimeout> | undefined;
  function mentionClose() {
    clearTimeout(mentionTimer); clearTimeout(mentionBlur);
    mention = null; mentionSeq++;
  }
  function mentionScan() {
    clearTimeout(mentionTimer); clearTimeout(mentionBlur);
    const caret = input?.selectionStart ?? draft.length;
    const m = /(^|[\s(])@([^\s@`]{1,60})$/.exec(draft.slice(0, caret));
    if (!m || !active) { mentionClose(); return; }
    const q = m[2], at = caret - q.length - 1, seq = ++mentionSeq, chat = active;
    mentionTimer = setTimeout(async () => {
      try {
        const items = await mentions(q, chat);
        if (seq !== mentionSeq || chat !== active) return;          // поки шукали, текст або розмова змінились
        mention = items.length ? { at, q, items, sel: 0, moved: false } : null;
      } catch { if (seq === mentionSeq) mention = null; }
    }, 140);
  }
  async function mentionPick(it: MentionItem) {
    if (!mention) return;
    // Слово беремо з живого тексту: поки підказка висіла, його могли дописати — тоді замінюємо все слово, а не шматок.
    const at = mention.at, word = /^@[^\s@`]*/.exec(draft.slice(at))?.[0] ?? "";
    if (!word.startsWith("@" + mention.q)) { mentionClose(); return; }    // текст уже інший — не псувати його
    const put = "`" + it.id + "` ", pos = at + put.length;
    draft = draft.slice(0, at) + put + draft.slice(at + word.length).replace(/^ /, "");
    mentionClose();
    await tick();
    input?.focus(); input?.setSelectionRange(pos, pos); grow();
  }
  function key(e: KeyboardEvent) {
    if (mention && !e.isComposing) {
      const n = mention.items.length;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); mention.sel = (mention.sel + (e.key === "ArrowDown" ? 1 : n - 1)) % n; mention.moved = true; return; }
      // Tab вставляє завжди; Enter — лише коли рядок обрано стрілками, інакше він, як і всюди, надсилає повідомлення.
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey && mention.moved)) { e.preventDefault(); mentionPick(mention.items[mention.sel]); return; }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); mentionClose(); return; }
    }
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !(touch.current && !e.ctrlKey && !e.metaKey)) {   // на дотику Enter — новий рядок
      e.preventDefault();
      go();
    }
  }
  function grow() {
    if (!input) return;
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 220) + "px";
  }
  $effect(() => { void [draft, busy, atts.length]; tick().then(grow); });   // поруч з'являються кнопки — поле вужчає, рядків більшає
  const hints = $derived.by(() => {
    if (!draft.startsWith("/") || /\s/.test(draft)) return [];
    const q = draft.slice(1).toLowerCase();
    return (commands ?? []).filter((c) => c.toLowerCase().includes(q)).slice(0, 8);
  });
</script>

{#if atts.length}
  <div class="atts">
    {#each atts as a, i (a.name + i)}
      <span class="att">
        {#if a.url}<img src={a.url} alt="" />{:else}<i>▤</i>{/if}
        <span class="an">{a.name}</span><small class="muted num">{sizeOf(a.bytes)}</small>
        <button onclick={() => dropAtt(i)} aria-label={t("Прибрати вкладення")}>×</button>
      </span>
    {/each}
  </div>
{/if}
<div class={["composer", { dragging }]} role="group" ondragover={(e) => { e.preventDefault(); dragging = true; }} ondragleave={() => (dragging = false)} ondrop={dropped}>
  <input type="file" multiple hidden bind:this={picker} onchange={(e) => { addFiles([...(e.currentTarget.files ?? [])]); e.currentTarget.value = ""; }} />
  <button class="clip" onclick={() => picker?.click()} title={t("Прикріпити файли")} aria-label={t("Прикріпити файли")}>＋</button>
  {#if mention}
    <div class="hints mentions glass-2" role="listbox" aria-label={t("Згадки")}>
      {#each mention.items as it, k (it.kind + it.id)}
        <button role="option" aria-selected={k === mention.sel} class={{ on: k === mention.sel }} onmousedown={(e) => { e.preventDefault(); mentionPick(it); }} onmouseenter={() => { if (mention) mention.sel = k; }}>
          <i class="chip">{mentionKind(it.kind)}</i><b>{it.id}</b>{#if it.kind !== "file" && it.name && it.name !== it.id}<span class="muted">{it.name}</span>{/if}{#if it.where}<span class="muted">· {it.where}</span>{/if}
        </button>
      {/each}
    </div>
  {/if}
  {#if hints.length}
    <div class="hints glass-2">
      {#each hints as h (h)}<button onclick={() => { draft = "/" + h + " "; input?.focus(); }}>/{h}</button>{/each}
    </div>
  {/if}
  <textarea bind:this={input} bind:value={draft} rows="1" spellcheck="false" placeholder={phone.current ? (busy ? t("Дописати…") : t("Повідомлення…")) : busy ? t("Допишіть агентові — побачить після поточного кроку") : t("Повідомлення агентові — @ знайде сутність чи файл")}
            onkeydown={key} oninput={() => { grow(); mentionScan(); }} onfocus={() => clearTimeout(mentionBlur)} onblur={() => { clearTimeout(mentionBlur); mentionBlur = setTimeout(mentionClose, 150); }}
            onpaste={pasted} aria-autocomplete="list"></textarea>
  {#if !busy || draft.trim() || atts.length}
    {#if phone.current}
      <button class="go" disabled={sending || (!draft.trim() && !atts.length)} aria-busy={sending} title={busy ? t("У чергу") : t("Надіслати")} aria-label={busy ? t("У чергу") : t("Надіслати")} onclick={go}>↑</button>
    {:else}
      <Button kind="accent" busy={sending} disabled={!draft.trim() && !atts.length} onclick={go}>{busy ? t("У чергу") : t("Надіслати")}</Button>
    {/if}
  {/if}
  {#if busy}
    <span title={stopping ? t("Агент уже зупиняється. Натисніть ще раз, щоб обірвати негайно.") : t("Перервати хід. Розмова лишається готовою до наступного повідомлення.")}>
      {#if phone.current}<button class="go stop" onclick={() => post({ interrupt: true })} aria-label={stopping ? t("Обірвати") : t("Зупинити")}>{stopping ? "×" : "■"}</button>
      {:else}<Button kind="danger" onclick={() => post({ interrupt: true })}>{stopping ? t("Обірвати") : t("Зупинити")}</Button>{/if}
    </span>
  {/if}
</div>

<style>
  .att { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 10px; background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-xs); max-width: 280px; }
  .att i { font-style: normal; color: var(--accent); }
  .atts { display: flex; flex-wrap: wrap; gap: 6px; padding: var(--s2) var(--s4) 0; border-top: 1px solid var(--line); }
  .atts + .composer { border-top: 0; }
  .att img { width: 28px; height: 28px; object-fit: cover; border-radius: 6px; }
  .an { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .att button { border: 0; background: none; color: var(--muted); font-size: 15px; padding: 0 2px; line-height: 1; }
  .att button:hover { color: var(--crit); }
  .clip { flex: none; width: 36px; height: 36px; border-radius: 50%; border: 0; background: var(--hover); color: var(--muted); font-size: 18px; box-shadow: inset 0 0 0 1px var(--line); transition: background var(--t-fast), color var(--t-fast); }
  .clip:hover { color: var(--accent); background: var(--accent-soft); }
  .composer.dragging { box-shadow: inset 0 0 0 2px var(--accent); background: var(--accent-soft); }
  .chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 10px; border-radius: 999px; border: 0; background: var(--hover); color: var(--muted); font-size: var(--f-xs); box-shadow: inset 0 0 0 1px var(--line); }
  input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .composer { position: relative; display: flex; align-items: flex-end; gap: var(--s2); padding: var(--s3) var(--s4); border-top: 1px solid var(--line); }
  textarea { flex: 1; resize: none; background: var(--hover); border: 0; border-radius: 16px; padding: 9px 14px; color: var(--text); font: inherit; font-size: var(--f-m); line-height: 1.4; box-shadow: inset 0 0 0 1px var(--line); max-height: 220px; }
  textarea:focus { outline: none; box-shadow: inset 0 0 0 1.5px var(--accent); }
  .hints { position: absolute; left: var(--s4); bottom: calc(100% - 4px); display: grid; border-radius: var(--r-s); padding: var(--s1); min-width: 240px; z-index: 2; }
  .hints button { border: 0; background: none; text-align: left; padding: 5px 10px; border-radius: 8px; font-family: var(--mono, ui-monospace, Consolas, monospace); font-size: var(--f-xs); color: var(--text); }
  .hints button:hover { background: var(--hover); }
  .mentions { max-width: min(720px, calc(100% - 2 * var(--s4))); max-height: min(320px, 50vh); overflow-y: auto; }
  .mentions button { display: flex; gap: 8px; align-items: baseline; white-space: nowrap; overflow: hidden; }
  .mentions button.on { background: var(--hover); }
  .mentions b { font-weight: 500; overflow: hidden; text-overflow: ellipsis; }
  .mentions span { font-family: var(--font, inherit); overflow: hidden; text-overflow: ellipsis; }
  .mentions .chip { font-style: normal; font-family: var(--font, inherit); flex: none; }
  .go { flex: none; width: 44px; height: 44px; border: 0; border-radius: 50%; background: var(--accent); color: var(--on-accent); font-size: 20px; font-weight: 700; line-height: 1; }
  .go:disabled { opacity: 0.45; }
  .go.stop { background: var(--crit); color: #fff; font-size: 14px; }
  @media (max-width: 760px) {
    .composer { padding: var(--s2); }
    .clip { width: 44px; height: 44px; }
    textarea { min-width: 0; min-height: 44px; }
  }
</style>
