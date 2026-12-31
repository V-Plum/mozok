<script lang="ts">
  // Перелік розмов із пошуком у всіх (AH-228): бічна колонка, на телефоні — вміст аркуша.
  import { locale, t } from "$lib/i18n.svelte";
  import { phone } from "$lib/phone.svelte";
  import type { ChatFound, ChatMeta, ChatsInfo } from "$lib/types";

  let { info, active, canAct, found, look = $bindable(), slim = false, onpick, onnew, ongo, onfold }: {
    info: ChatsInfo; active: string | null; canAct: boolean; found: ChatFound[] | null; look: string; slim?: boolean;
    onpick: (id: string) => void; onnew: () => void; ongo: (chat: string, match?: string, seq?: number) => void; onfold?: () => void;
  } = $props();
</script>

{#snippet newChat()}
  <button class="chat new" disabled={info.chats.length >= info.max} title={t("Нова розмова")} onclick={onnew}><span class="plus">＋</span><span class="name">{t("Нова розмова")}</span></button>
{/snippet}

{#snippet chatRow(c: ChatMeta)}
  <button class={["chat", { on: c.id === active }]} title={c.title} onclick={() => onpick(c.id)}>
    <span class={["dot", { busy: c.busy, wait: c.waiting > 0, unread: c.unread && c.id !== active }]}></span>
    <span class="name">{c.title}</span>
    {#if c.waiting}<span class="badge num" title={t("чекає вашого дозволу")}>{c.waiting}</span>{/if}
  </button>
{/snippet}

{#snippet lookup()}
  <input class="look" type="search" bind:value={look} placeholder={t("Пошук у розмовах")} aria-label={t("Пошук у розмовах")} spellcheck="false" autocomplete="off"
         onkeydown={(e) => { if (e.key === "Escape" && look) { e.stopPropagation(); look = ""; } }} />
{/snippet}

{#snippet results()}
  <div class="found" aria-live="polite">
    {#each found ?? [] as f (f.chat)}
      <button class="chat" title={f.title} onclick={() => ongo(f.chat)}><span class="name"><b>{f.title}</b></span></button>
      {#each f.hits as h (h.seq)}
        <button class="piece" onclick={() => ongo(f.chat, h.match, h.seq)}><span class="muted">{h.who === "user" ? t("Ви") : t("Агент")} · {new Date(h.t * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" })}</span><span>{h.before}<mark>{h.match}</mark>{h.after}</span></button>
      {/each}
      {#if f.more}<p class="muted">{t("і ще збігів: {n}", { n: f.more })}</p>{/if}
    {:else}
      <p class="muted">{t("Нічого не знайдено. Шукаю у ваших словах і відповідях агента в усіх відкритих розмовах.")}</p>
    {/each}
  </div>
{/snippet}

{#if phone.current}
  <div class="list">
    {@render lookup()}
    {#if found}{@render results()}{:else}
      {#each info.chats as c (c.id)}{@render chatRow(c)}{/each}
      {#if canAct}{@render newChat()}{/if}
    {/if}
  </div>
{:else}
  <aside class={["glass-2", "rise", { slim }]}>
    <button class="chat fold" onclick={onfold} title={slim ? t("Показати список розмов") : t("Згорнути список розмов")} aria-expanded={!slim}>
      <span class={["arrow", { back: !slim }]}>›</span><span class="name muted">{t("Розмови")}</span>
    </button>
    {#if !slim}{@render lookup()}{/if}
    {#if found && !slim}{@render results()}{:else}
      {#each info.chats as c (c.id)}
        {@render chatRow(c)}
      {/each}
      {#if canAct}
        {@render newChat()}
      {/if}
    {/if}
  </aside>
{/if}

<style>
  aside.slim { padding: var(--s2) 6px; }
  .slim .chat { justify-content: center; padding: var(--s2) 0; }
  .slim .chat .name { display: none; }
  .slim .badge { position: absolute; transform: translate(10px, -9px); padding: 0 5px; }
  .chat.fold { font-size: var(--f-xs); }
  .arrow { display: inline-block; width: 12px; text-align: center; font-size: 15px; line-height: 1; transition: transform 220ms var(--ease); }
  .arrow.back { transform: rotate(180deg); }
  .plus { width: 12px; text-align: center; }
  aside { border-radius: var(--r-m); padding: var(--s2); display: flex; flex-direction: column; gap: 2px; overflow-y: auto; }
  .chat { position: relative; display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); background: none; text-align: left; color: var(--muted); transition: background var(--t-fast); }
  .chat:hover { background: var(--hover); }
  .chat.on { background: var(--accent-soft); color: var(--text); font-weight: 600; }
  .chat.new { color: var(--accent); margin-top: var(--s2); }
  .chat .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--unknown); flex: none; }
  .dot.busy { background: var(--accent); animation: breathe 1.4s var(--ease) infinite; }
  .dot.unread { background: var(--ok); box-shadow: 0 0 0 3px color-mix(in oklch, var(--ok) 25%, transparent); }
  .dot.wait { background: var(--warn); animation: breathe 1.4s var(--ease) infinite; }
  .badge { background: var(--warn); color: #1b1300; border-radius: 999px; padding: 0 7px; font-size: 11px; font-weight: 700; }
  input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .list { display: grid; gap: 2px; }
  .list .chat { min-height: 48px; padding: 0 var(--s3); font-size: var(--f-m); color: var(--text); gap: var(--s3); }
  .list .chat.new { color: var(--accent); }
  .look { width: 100%; min-height: 34px; padding: 0 var(--s3); margin-bottom: var(--s1); border: 0; border-radius: var(--r-s); background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); font-size: var(--f-s); }
  .list .look { min-height: 44px; }
  .found { display: grid; grid-template-columns: minmax(0, 1fr); gap: 2px; }
  .found p { font-size: var(--f-xs); padding: var(--s1) var(--s3); margin: 0; }
  .piece { display: grid; gap: 2px; padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); background: none; text-align: left; font-size: var(--f-xs); line-height: 1.4; overflow-wrap: anywhere; }
  .piece:hover { background: var(--hover); }
  .piece .muted { font-size: 11px; }
  .piece mark { background: color-mix(in oklch, var(--warn) 35%, transparent); color: inherit; border-radius: 3px; }
</style>
