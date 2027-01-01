<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { MediaQuery } from "svelte/reactivity";
  import { fade } from "svelte/transition";
  import { chatAbout, chatNew, chatPost, core, home, isWeb, relang, remote, runAction, setupDo, ui, why } from "$lib/core.svelte";
  import { pin } from "$lib/ownerPin.svelte";
  import PinDialog from "$lib/ui/PinDialog.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import { readLog } from "$lib/journalLog.svelte";
  import Agents from "$lib/pages/Agents.svelte";
  import Approvals from "$lib/pages/Approvals.svelte";
  import Backups from "$lib/pages/Backups.svelte";
  import Chats from "$lib/pages/Chats.svelte";
  import Data from "$lib/pages/Data.svelte";
  import Errands from "$lib/pages/ErrandsHome.svelte";
  import Inbox from "$lib/pages/Inbox.svelte";
  import Jobs from "$lib/pages/Jobs.svelte";
  import Journal from "$lib/pages/Journal.svelte";
  import Memory from "$lib/pages/Memory.svelte";
  import Roles from "$lib/roles/Roles.svelte";
  import Network from "$lib/pages/Network.svelte";
  import OwnerEntry from "$lib/pages/OwnerEntry.svelte";
  import Overview from "$lib/pages/Overview.svelte";
  import Pair from "$lib/pages/Pair.svelte";
  import Settings from "$lib/pages/Settings.svelte";
  import Setup from "$lib/pages/Setup.svelte";
  import Tour, { tourSeen } from "$lib/pages/Tour.svelte";
  import Updates from "$lib/pages/Updates.svelte";
  import { entry, watchOwnerLink } from "$lib/owner.svelte";
  import { phone } from "$lib/phone.svelte";
  import { applyPrefs, prefs } from "$lib/prefs.svelte";
  import { pushSync } from "$lib/push.svelte";
  import { openSetting, settingPlaces } from "$lib/settings/places.svelte";
  import SettingsTabs from "$lib/settings/SettingsTabs.svelte";
  import { inShell } from "$lib/shell.svelte";
  import { badge, together, type Badge } from "$lib/shell/badges";
  import { watchCards } from "$lib/shell/cards.svelte";
  import { headline, subline } from "$lib/shell/headline";
  import { launch } from "$lib/shell/launch";
  import MoreSheet from "$lib/shell/MoreSheet.svelte";
  import MuteMenu from "$lib/shell/MuteMenu.svelte";
  import { muteMenu } from "$lib/shell/mute.svelte";
  import { watchInbox } from "$lib/shell/osNotify.svelte";
  import { MAIN, PAGES, visiblePages, type PageId } from "$lib/shell/pages";
  import Sidebar from "$lib/shell/Sidebar.svelte";
  import { toast } from "$lib/shell/toast.svelte";
  import Toasts from "$lib/shell/Toasts.svelte";
  import { watchTray } from "$lib/shell/tray.svelte";
  import type { ActionDef, Health } from "$lib/types";
  import Dialog from "$lib/ui/Dialog.svelte";
  import DemoBar from "$lib/ui/DemoBar.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Icon from "$lib/ui/Icon.svelte";
  import Palette from "$lib/ui/Palette.svelte";
  import Quit from "$lib/ui/Quit.svelte";
  import Seg from "$lib/ui/Seg.svelte";
  import { upd } from "$lib/update.svelte";

  const pages = $derived(visiblePages());

  let page = $state<PageId>("overview");
  // Розділ зник із меню (власник звузив рівень цього пристрою): на ньому не лишаємось, і вже завантажене зникає з екрана.
  $effect(() => {
    if (!core.features && page === "setup") return;      // чи є майстер, стане відомо за мить: адреса, що веде на нього, не губиться
    if (!pages.some((p) => p.id === page)) page = "overview";
  });
  const st = $derived(core.state);
  let pending = $state<ActionDef | null>(null); // дія, що чекає підтвердження
  let slim = $state(localStorage.getItem("cc.slim") === "1"); // бічну панель згорнуто до значків
  $effect(() => localStorage.setItem("cc.slim", slim ? "1" : "0"));
  let dataTab = $state<"model" | "collector" | "store">("model");
  let agentView = $state<"chats" | "errands" | "roles" | "memory" | "terminals">((["terminals", "errands", "roles", "memory"] as const).find((v) => v === localStorage.getItem("cc.agents")) ?? "chats");
  $effect(() => localStorage.setItem("cc.agents", agentView));
  $effect(() => { if (core.features?.demo && agentView === "terminals") agentView = "chats"; });   // у демо термінали порожні
  const overall = $derived<Health>(!core.online && core.problem ? "crit" : !core.seen ? "unknown" : !core.online ? "crit" : (st?.state ?? "unknown"));
  const noHome = $derived(core.features?.home === false); // Home Assistant ще не під'єднано
  const head = $derived(headline(noHome));
  const narrow = new MediaQuery("max-width: 1179px"), narrower = new MediaQuery("max-width: 1349px");
  const tight = $derived(upd.status === "available" || upd.status === "installing" ? narrower.current : narrow.current);   // поруч ще пігулка оновлення
  const current = $derived(PAGES.find((p) => p.id === page)!);

  // Вхідна скринька (AH-209): скільки всього чекає на людину; запити агентів важливіші за новини.
  const inbox = $derived(st?.inbox ?? []);
  const needs = $derived(inbox.filter((i) => i.kind === "ask" || i.kind === "approval" || i.kind === "unknown").length);
  const unread = $derived(inbox.filter((i) => i.kind === "done" || i.kind === "failed").length);
  const marks = $derived(Object.fromEntries(pages.map((p) => [p.id, badge(p.id, needs, unread)])) as Record<string, Badge | null>);
  const mainPages = $derived(!phone.current || pages.length <= 5 ? pages : MAIN.map((id) => pages.find((p) => p.id === id)).filter((p) => !!p).slice(0, 4));
  const restPages = $derived(pages.filter((p) => !mainPages.includes(p)));
  let more = $state(false);
  $effect(() => { if (!phone.current) more = false; });
  const restMark = $derived(together(restPages.map((p) => marks[p.id]).filter((m) => !!m)));
  // Запити, що чекають рішення: на телефоні — рядок під шапкою, а не картки поверх пів екрана. Запит відкритої розмови видно в ній самій.
  const waiting = $derived(inbox.filter((i) => i.kind === "approval" || (i.kind === "ask" && i.chat !== ui.chat)));
  // На «Розмовах» про запити інших розмов каже число біля назви: рядок лише забирав би місце.
  const waitBar = $derived(phone.current && waiting.length > 0 && page !== "inbox" && !(page === "agents" && agentView === "chats" && waiting.every((i) => i.kind === "ask")));
  function openChat(id: string) {
    if (!id) return;
    localStorage.setItem("cc.chat", id);
    ui.openChat = id;
    agentView = "chats";
    page = "agents";
  }
  // «Спитати агента про це» (AH-212): ядро відкриває розмову з довідкою про проблему, картку чи запис журналу.
  let asking = $state("");
  const canAsk = $derived((!isWeb || core.web.level === "full") && core.features?.agents !== false); // «Спитати агента» починає розмову: лише повний рівень (AH-257) і лише де є агент
  async function askAgent(kind: "alert" | "journal" | "incident", id: string) {
    if (asking) return;
    asking = kind + ":" + id;
    try {
      openChat((await chatAbout(kind, id)).opened);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      asking = "";
    }
  }
  let tour = $state(false);           // перші кроки після майстра (AH-214); повторити — у «Налаштуваннях»
  // Палітра команд (AH-211): Ctrl+K або пошук у меню.
  let palette = $state(false);
  let unsent = $state("");            // питання, яке не вдалося поставити: повертається в поле, а не губиться
  const agentPage = $derived(pages.some((p) => p.id === "agents"));
  const places = $derived([
    ...pages.map((p) => ({ id: p.id as string, page: p.id as string, title: p.title() })),
    ...(agentPage ? [{ id: "agents.chats", title: t("Розмови") }, { id: "agents.errands", title: t("Доручення") }, { id: "agents.roles", title: t("Ролі") }, { id: "agents.memory", title: t("Пам'ять") }, ...(core.features?.demo ? [] : [{ id: "agents.terminals", title: t("Термінали") }])].map((x) => ({ ...x, page: "agents", under: t("Агенти") })) : []),
    ...(pages.some((p) => p.id === "data") ? [{ id: "data.model", title: t("Модель будинку") }, { id: "data.collector", title: t("Колектор") }, { id: "data.store", title: t("База") }].map((x) => ({ ...x, page: "data", under: t("Дані") })) : []),
    ...settingPlaces(),
  ]);
  function openPlace(id: string) {
    const [p, tab] = id.split(".");
    if (p === "agents" && tab) agentView = tab as typeof agentView;
    if (p === "data" && tab) dataTab = tab as typeof dataTab;
    if (p === "settings") openSetting(tab);
    page = p as PageId;
  }
  // Питання з палітри — звичайна нова розмова: та сама довідка про дім і ті самі запити дозволів.
  async function askNew(text: string) {
    let id = "";
    try {
      const title = text.replace(/\s+/g, " ").slice(0, 60);
      id = (await chatNew({ title, mode: "manual", snapshot: prefs.chatSnapshot })).opened ?? "";
      if (id) { ui.draft = { chat: id, text }; await chatPost(id, { send: text, after: 0 }); ui.draft = null; }
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      if (!id) { unsent = text; palette = true; }
    }
    openChat(id);                                  // і після збою: розмова вже є, а невідправлене питання стоїть у полі
  }
  function hotkey(e: KeyboardEvent) {
    // На латинській розкладці вирішує літера, на решті — місце клавіші: на українській там «л». У терміналі Ctrl+K — команда самої оболонки.
    if (!(/^[a-z]$/i.test(e.key) ? e.key.toLowerCase() === "k" : e.code === "KeyK") || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.repeat) return;
    if ((e.target as HTMLElement | null)?.closest?.(".xterm")) return;
    e.preventDefault();
    if (palette) palette = false;
    else openPalette();
  }
  function openPalette() {
    if (!pending && !quitting && !(isWeb && (core.web.paired === false || entry.open)) && !document.querySelector('[aria-modal="true"]')) palette = true;
  }
  $effect(() => { if (pending || quitting) palette = false; });   // підтвердження з трея чи сповіщення не ховається під палітрою
  watchCards();
  watchInbox();
  watchTray({ overall: () => overall, headline: () => head, needs: () => needs });
  onMount(watchOwnerLink);
  $effect(() => { void [core.online, core.web.paired]; untrack(pushSync); });      // підписку поновлює кожне відкриття сторінки
  $effect(() => {
    if (!inShell) document.title = (needs + unread ? `(${needs + unread}) ` : "") + "Mozok";
  });
  // Що вміє це встановлення: перечитуємо з кожним новим з'єднанням (ядро могло перезапуститись із плагінами).
  $effect(() => {
    if (core.online) home().catch(() => {});
  });
  // Новий дім: перше, що видно, — майстер. Один раз за запуск, і лише якщо не просили іншої сторінки.
  let greeted = false;
  $effect(() => {
    if (greeted || !core.features) return;
    greeted = true;
    if (core.features.setup && !core.features.home && page === "overview" && !remote()) page = "setup";
  });
  async function openWizard() {
    try {
      await setupDo("start");
      await home();
      page = "setup";
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    }
  }
  async function execute(a: ActionDef) {
    pending = null;
    const r = await runAction(a.id, a.risk !== "safe", undefined, a.risk === "dangerous" ? a.target : undefined);
    toast(r.ok, r.result);
    if (page === "journal") await readLog();
  }
  function request(id: string) {
    const a = core.actions[id];
    if (!a || core.running[id]) return;
    if (a.risk === "safe") execute(a);
    else pending = a;
  }
  let quitting = $state(false);
  let sub = $state(""); // вкладка всередині сторінки: `--page data.collector`
  function go(p: string | null | undefined, action?: string | null) {
    const [id, tab = ""] = (p ?? "").split(".");
    if (id && PAGES.some((x) => x.id === id)) {
      page = id as PageId;
      sub = tab;
      if (id === "settings") openSetting(tab);
    }
    if (action && core.actions[action]) request(action);
  }

  $effect(() => {
    void [prefs.theme, prefs.hue, prefs.glass, prefs.compact, prefs.anim, prefs.closeToTray, prefs.startHidden, prefs.autoUpdate, prefs.lang, prefs.groupOrder, prefs.groupHidden];
    applyPrefs();
  });

  // Зміна мови: ядро має відповідати новою мовою, меню трея — показати нові підписи.
  let langSeen: string | null = null;
  $effect(() => {
    const now = lang();
    if (langSeen !== null && langSeen !== now) relang();
    langSeen = now;
  });
  onMount(() => launch(go, () => (quitting = true)));
</script>

<svelte:window onkeydown={hotkey} />

{#if isWeb && entry.open}
  <OwnerEntry />
{:else if isWeb && core.web.paired === false}
  <Pair />
{:else}
<div class={["shell", { slim }]}>
  <Sidebar bind:page bind:slim bind:more {overall} {mainPages} {restPages} {marks} {restMark} onpalette={openPalette} />

  <main>
    <header class={["bar", { two: page === "settings" && tight }]}>
      <h1>{current.title()}</h1>
      {#if page === "agents"}
        <Seg bind:value={agentView} label={t("Агенти")} options={[["chats", t("Розмови")], ["errands", t("Доручення")], ["roles", t("Ролі")], ["memory", t("Пам'ять")], ...(core.features?.demo ? [] : [["terminals", core.features?.helper ? t("Термінали й {name}", { name: core.features.helper }) : t("Термінали")] as [typeof agentView, string]])]} />
      {:else if page === "data"}
        <Seg bind:value={dataTab} label={t("Дані")} options={[["model", t("Модель будинку")], ["collector", t("Колектор")], ["store", t("База")]]} />
      {:else if page === "settings"}
        <SettingsTabs />
      {/if}
      <div class="grow"></div>
      {#if upd.status === "available" || upd.status === "installing"}
        <button class="pill new" title={t("Є версія {v}", { v: upd.next })} onclick={() => openPlace("settings.about")} transition:fade={{ duration: 140 }}>
          <Icon name="updates" size={16} />
          <span class="num">{upd.status === "installing" ? t("Оновлююсь…") : phone.current ? upd.next : t("Є версія {v}", { v: upd.next })}</span>
        </button>
      {/if}
      {#if st}<MuteMenu {st} />{/if}
    </header>
    <DemoBar />
    {#if waitBar}
      <button class="waits" onclick={() => { const one = waiting.length === 1 && waiting[0].kind === "ask" ? waiting[0].chat : ""; if (one) openChat(one); else page = "inbox"; }}>
        <Dot state="warn" size="s" />
        <span>{waiting.length === 1 && waiting[0].name ? `${waiting[0].name}: ${waiting[0].question ? t("агент питає") : waiting[0].plan ? t("агент подав план") : t("агент просить дозволу")}` : t("Чекає на ваше рішення: {n}", { n: waiting.length })}</span>
        <b>{t("Переглянути")}</b>
      </button>
    {/if}

    {#key page}
      <section class={{ fill: page === "setup" || (page === "agents" && agentView === "chats") }}>
        {#if page === "setup"}
          <Setup {toast} onclose={() => { page = "overview"; home().catch(() => {}); if (!tourSeen()) tour = true; }} />
        {:else if page === "overview"}
          <Overview {overall} headline={head} subline={subline(noHome)} {noHome} {canAsk} {asking} {toast} onrequest={request} onask={askAgent} onconnect={() => openPlace(core.features?.setup ? "setup" : "settings.ha")} />
        {:else if page === "inbox"}
          <Inbox {toast} onchat={openChat} onoverview={() => (page = "overview")} onboard={() => { localStorage.setItem("cc.errands", "board"); openPlace("agents.errands"); }} onask={canAsk ? askAgent : undefined} {asking} />
        {:else if page === "jobs"}
          <Jobs {toast} />
        {:else if page === "backups"}
          <Backups {toast} />
        {:else if page === "updates"}
          <Updates {toast} onsetup={() => openPlace("settings.ha")} onchat={openChat} />
        {:else if page === "agents"}
          {#if agentView === "chats"}<Chats {toast} onsetup={remote() ? undefined : openWizard} />{:else if agentView === "errands"}<Errands {toast} onchat={openChat} />{:else if agentView === "roles"}<Roles {toast} />{:else if agentView === "memory"}<Memory {toast} />{:else}<Agents {toast} />{/if}
        {:else if page === "data"}
          <Data {toast} start={sub} bind:tab={dataTab} />
        {:else if page === "journal"}
          <Journal {toast} {agentPage} {canAsk} {asking} onchat={openChat} onask={askAgent} />
        {:else if page === "network"}
          <Network {toast} onsetup={() => openPlace("settings.router")} />
        {:else if page === "settings"}
          <Settings {toast} onrequest={request} onwizard={openWizard} ontour={() => (tour = true)} />
        {:else}
          <article class="card glass-2 rise soon">
            <Icon name={current.id} size={28} />
            <p>{(current as { soon?: () => string }).soon?.() ?? ""}</p>
            <p class="muted">{t("Розділ ще в роботі.")}</p>
          </article>
        {/if}
      </section>
    {/key}
  </main>
</div>
{/if}

{#if quitting}
  <Quit oncancel={() => (quitting = false)} />
{/if}
{#if pending}
  <Dialog action={pending} onconfirm={() => execute(pending!)} oncancel={() => (pending = null)} />
{/if}

{#if more}
  <MoreSheet bind:page pages={restPages} {marks} onclose={() => (more = false)} onpalette={() => (palette = true)} />
{/if}

<Approvals {toast} hidden={page === "inbox" || phone.current || palette} onchat={openChat} />

{#if tour}<Tour pages={pages.map((p) => p.id)} onpage={openPlace} onclose={() => (tour = false)} />{/if}

{#if palette}
  <Palette {places} text={unsent} agents={agentPage && canAsk} canAct={!isWeb || core.web.can_act} onclose={() => { palette = false; unsent = ""; }} onplace={openPlace} onaction={request} onchat={openChat} onask={askNew} />
{/if}

<Toasts />
{#if pin.asking}<PinDialog />{/if}

{#if muteMenu.open}
  <div class="catch" onclick={() => (muteMenu.open = false)} role="presentation" transition:fade={{ duration: 80 }}></div>
{/if}

<style>
  .shell { display: grid; grid-template-columns: 220px 1fr; grid-template-rows: minmax(0, 1fr); height: 100vh; height: 100dvh; }
  .grow { flex: 1; }
  .shell { transition: grid-template-columns 220ms var(--ease); }
  .shell.slim { grid-template-columns: 76px 1fr; }
  main { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  /* Сітка відступів: від краю вікна до будь-якої панелі — --s3; між панелями й картками — --s4.
     Правий відступ вмісту = 2px + смуга прокрутки 10px, тож теж --s3. */
  .bar { display: flex; align-items: center; gap: var(--s3); padding: var(--s5) var(--s3) var(--s2) var(--s4); }
  .bar :global(.seg) { margin-left: var(--s2); }
  /* Шість вкладок налаштувань поруч із назвою не вміщаються: окремим рядком */
  .bar.two { flex-wrap: wrap; row-gap: var(--s1); }
  .bar.two::before { content: ""; order: 2; flex: 0 0 100%; }
  .bar.two :global(.seg) { order: 3; margin-left: 0; }
  h1 { font-size: var(--f-l); font-weight: 500; letter-spacing: -0.02em; }
  section { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; padding: var(--s3) 2px var(--s3) var(--s4); display: grid; grid-auto-rows: max-content; gap: var(--s4); align-content: start; }
  /* Сторінка на всю висоту (розмови): без власної прокрутки, нижній край — на рівні бічної панелі */
  section.fill { display: flex; flex-direction: column; overflow: hidden; scrollbar-gutter: auto; padding-right: var(--s3); gap: var(--s4); }
  .pill {
    display: flex; align-items: center; gap: var(--s2); padding: var(--s1) var(--s4); min-height: 36px;
    border: 0; border-radius: 999px; background: var(--hover); color: var(--muted);
    transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  .pill:hover { color: var(--text); }
  .pill.new { background: var(--accent-soft); color: var(--accent); }
  .catch { position: fixed; inset: 0; z-index: 5; }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .soon { padding: var(--s6); display: grid; gap: var(--s2); justify-items: start; color: var(--text); }
  .soon :global(svg) { color: var(--accent); margin-bottom: var(--s2); }
  .waits { display: flex; align-items: center; gap: var(--s2); margin: var(--s2) var(--s3) 0; padding: var(--s2) var(--s4); min-height: 44px; border: 0; border-radius: var(--r-m); text-align: left;
           background: color-mix(in oklch, var(--warn) 16%, transparent); box-shadow: inset 0 0 0 1px color-mix(in oklch, var(--warn) 55%, transparent); }
  .waits span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  @media (max-width: 760px) {
    .shell, .shell.slim { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) auto; }
    /* Шапка (AH-274): назва й сповіщення — перший рядок, вкладки — завжди другий, на всю ширину */
    .bar { padding: calc(var(--s3) + env(safe-area-inset-top)) var(--s3) var(--s1) var(--s4); flex-wrap: wrap; gap: var(--s2); }
    .bar > .grow { display: none; }
    h1 { font-size: 22px; }
    .bar.two { row-gap: 0; }
    .bar :global(.seg) { order: 3; flex: 1 0 100%; margin: 0; }
    .bar .pill { padding: 0 var(--s3); min-height: 40px; white-space: nowrap; }
    section { padding: var(--s3) var(--s3) var(--s5); scrollbar-gutter: auto; }
    section { grid-template-columns: minmax(0, 1fr); }
  }
</style>
