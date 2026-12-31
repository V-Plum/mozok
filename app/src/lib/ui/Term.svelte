<script lang="ts">
  // Термінал сесії з хоста: лише показує й передає клавіші. Нова сесія чи її перезапуск — новий екземпляр ({#key}).
  import { onMount } from "svelte";
  import { FitAddon } from "@xterm/addon-fit";
  import { Terminal } from "@xterm/xterm";
  import "@xterm/xterm/css/xterm.css";
  import { agentSocket } from "$lib/core.svelte";
  import { N } from "$lib/i18n.svelte";
  import { canPaste, copyText, menu, type MenuItem } from "$lib/menu";
  import { prefs } from "$lib/prefs.svelte";

  let { id, url, onexit, focus = true }: { id: string; url: string; onexit?: () => void; focus?: boolean } = $props();
  let box: HTMLDivElement;
  let linked = $state(false);
  let term: Terminal | null = null;

  // Права кнопка в терміналі: те саме, що вміють клавіші (AH-250).
  function items(): MenuItem[] {
    const tm = term;
    if (!tm) return [];
    const sel = tm.getSelection();
    const out: MenuItem[] = [{ label: N("Копіювати"), disabled: !sel, run: async () => { await copyText(sel); tm.clearSelection(); tm.focus(); } }];
    if (canPaste()) out.push({ label: N("Вставити"), disabled: !linked, run: async () => { const text = await navigator.clipboard.readText(); if (text) tm.paste(text); tm.focus(); } });
    out.push({ label: N("Виділити все"), run: () => tm.selectAll() });
    return out;
  }

  function palette() {
    const forced = document.documentElement.dataset.theme;
    const dark = forced ? forced === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    return dark
      ? { background: "#0c0e10", foreground: "#e6e9ee", cursor: "#e6e9ee", selectionBackground: "#3a4a5c" }
      : { background: "#f6f7fa", foreground: "#14171c", cursor: "#14171c", selectionBackground: "#c5d6ea" };
  }
  onMount(() => {
    const tm = new Terminal({
      fontFamily: '"Cascadia Mono", "Cascadia Code", Consolas, monospace', fontSize: 13, lineHeight: 1.15,
      cursorBlink: true, scrollback: 5000, theme: palette(), allowProposedApi: true,
    });
    const fit = new FitAddon();
    tm.loadAddon(fit);
    tm.open(box);
    fit.fit();
    term = tm;
    const ws = agentSocket(url, id);
    const send = (m: object) => ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify(m));
    ws.onopen = () => {
      linked = true;
      // Хвіст виводу TUI міг початися з середини кадру: зміна розміру змушує програму перемалювати екран.
      send({ t: "r", c: tm.cols, r: Math.max(5, tm.rows - 1) });
      setTimeout(() => send({ t: "r", c: tm.cols, r: tm.rows }), 150);
    };
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "o") tm.write(m.d);
      else if (m.t === "x") onexit?.();
    };
    ws.onclose = () => (linked = false);
    tm.onData((d) => send({ t: "i", d }));
    tm.onResize(({ cols, rows }) => send({ t: "r", c: cols, r: rows }));
    // Ctrl+V — вставка засобами браузера; Ctrl+C з виділенням — копіювання, без виділення — переривання.
    tm.attachCustomKeyEventHandler((e) => {
      if (e.type !== "keydown" || !e.ctrlKey || e.altKey) return true;
      if (e.key.toLowerCase() === "v") return false;
      if (e.key.toLowerCase() === "c" && tm.hasSelection()) {
        copyText(tm.getSelection()).catch(() => {});
        tm.clearSelection();
        return false;
      }
      return true;
    });
    const watcher = new ResizeObserver(() => fit.fit());
    watcher.observe(box);
    if (focus) tm.focus();
    return () => { watcher.disconnect(); ws.onclose = null; ws.close(); tm.dispose(); term = null; };
  });
  $effect(() => {
    void [prefs.theme];
    if (term) term.options.theme = palette();
  });
</script>

<!-- Відступи — на зовнішньому блоці: xterm рахує рядки за висотою свого контейнера разом із його відступами -->
<div class={["term", { off: !linked }]} {@attach menu(items)}><div class="screen" bind:this={box}></div></div>

<style>
  /* Непрозора «шибка»: текст TUI має читатись незалежно від скла навколо. Висоту задає сторінка (--term-h). */
  .term {
    height: var(--term-h, 320px); padding: var(--s2) var(--s2) var(--s2) var(--s3);
    background: light-dark(#f6f7fa, #0c0e10); transition: opacity var(--t-fast) var(--ease);
  }
  :global([data-theme="dark"]) .term { background: #0c0e10; }
  :global([data-theme="light"]) .term { background: #f6f7fa; }
  .term.off { opacity: 0.6; }
  .screen { height: 100%; }
  .term :global(.xterm-viewport) { background: transparent !important; }
</style>
