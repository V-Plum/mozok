<script lang="ts">
  // Термінал сесії з хоста: лише показує й передає клавіші. Нова сесія чи її перезапуск — новий екземпляр ({#key}).
  import { onMount } from "svelte";
  import { FitAddon } from "@xterm/addon-fit";
  import { WebLinksAddon } from "@xterm/addon-web-links";
  import { Terminal } from "@xterm/xterm";
  import "@xterm/xterm/css/xterm.css";
  import { agentSocket, isWeb } from "$lib/core.svelte";
  import { inShell } from "$lib/shell.svelte";
  import { N, t } from "$lib/i18n.svelte";
  import { canPaste, copyText, menu, type MenuItem } from "$lib/menu";
  import { prefs } from "$lib/prefs.svelte";

  // url — адреса хоста терміналів: сторінка показує термінал, лише коли хост є; сам канал іде через ядро.
  let { id, onexit, focus = true }: { id: string; url?: string; onexit?: () => void; focus?: boolean } = $props();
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
    // Посилання входу в Claude Code чи Codex на сервері відкриває той, хто за браузером. Сторінка не дізнається, звідки прийшли.
    // href, а не текст: схожі літери в назві сайту тоді видно як xn--…
    const real = (url: string) => { try { const u = new URL(url); return u.protocol === "https:" ? u.href : ""; } catch { return ""; } };
    const visit = (url: string) => window.open(url, "_blank", "noopener,noreferrer");
    const links = isWeb && !inShell;
    const tm = new Terminal({
      // Claude Code ховає адресу за текстом (OSC 8): справжню показуємо до переходу.
      ...(links && { linkHandler: { activate: (_e: MouseEvent, url: string) => { const to = real(url); if (to && confirm(t("Програма в терміналі пропонує відкрити цю адресу:") + "\n\n" + to)) visit(to); } } }),
      fontFamily: '"Cascadia Mono", "Cascadia Code", Consolas, monospace', fontSize: 13, lineHeight: 1.15,
      cursorBlink: true, scrollback: 5000, theme: palette(), allowProposedApi: true,
    });
    const fit = new FitAddon();
    tm.loadAddon(fit);
    if (links) tm.loadAddon(new WebLinksAddon((_e, url) => { const to = real(url); if (to) visit(to); }));
    tm.open(box);
    fit.fit();
    term = tm;
    let ws: WebSocket | null = null;
    let gone = false;
    let ended = false; // програма в терміналі завершилась: під'єднуватись наново нема до чого
    let again = 0;
    let tries = 0;
    const send = (m: object) => ws?.readyState === WebSocket.OPEN && ws.send(JSON.stringify(m));
    // Канал іде через ядро (підпис власника — лише для нього), тож перезапуск ядра його рве, хоча сама сесія
    // в хості терміналів жива. Тому під'єднуємось наново, рідше з кожною невдачею; хост щоразу віддає хвіст
    // виводу — екран перед ним очищаємо, щоб він не подвоївся.
    const retry = () => {
      linked = false;
      if (gone || ended || tries > 8) return; // сесії чи хоста вже немає: кілька хвилин спроб — і досить
      clearTimeout(again);
      again = window.setTimeout(link, Math.min(15000, 1500 * 2 ** Math.min(tries++, 4)));
    };
    const link = () => {
      // Адресу каналу підписує оболонка, тож сокет з'являється не одразу; термінал за цей час уже намальовано.
      agentSocket(id).then((sock) => {
        if (gone) return sock.close();
        ws = sock;
        let fresh = true;
        sock.onopen = () => {
          linked = true;
          tries = 0;
          // Хвіст виводу TUI міг початися з середини кадру: зміна розміру змушує програму перемалювати екран.
          send({ t: "r", c: tm.cols, r: Math.max(5, tm.rows - 1) });
          setTimeout(() => send({ t: "r", c: tm.cols, r: tm.rows }), 150);
        };
        sock.onmessage = (e) => {
          const m = JSON.parse(e.data);
          if (m.t === "h" && fresh) { fresh = false; tm.reset(); if (m.alive === false) ended = true; }
          else if (m.t === "o") tm.write(m.d);
          else if (m.t === "x") { ended = true; onexit?.(); }
        };
        sock.onclose = retry; // причину відмови браузер не каже (код завжди 1006), тож просто пробуємо ще
      }).catch(retry);
    };
    link();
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
    return () => {
      gone = true;
      clearTimeout(again);
      watcher.disconnect();
      if (ws) { ws.onclose = null; ws.close(); }
      tm.dispose();
      term = null;
    };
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
