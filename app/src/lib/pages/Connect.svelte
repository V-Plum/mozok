<script lang="ts">
  // Власна сторінка оболонки (AH-185): вибір ролі, пошук сервера, очікування з'єднання.
  import { onMount } from "svelte";
  import { shutdownCore } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { applyPrefs, wearLook } from "$lib/prefs.svelte";
  import { findServers, loadMode, openServer, probeServer, setRole, shell, type FoundServer } from "$lib/shell.svelte";
  import { checkUpdate, installUpdate, upd } from "$lib/update.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Mark from "$lib/ui/Mark.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  const mode = $derived(shell.mode!);
  const serving = $derived(mode.role === "server"); // зараз цей комп'ютер веде дім
  type View = "role" | "find" | "wait";
  let view = $state<View>(shell.mode?.role === "client" ? (shell.setup ? "find" : "wait") : "role");
  let servers = $state<FoundServer[]>([]);
  let looking = $state(false);
  let address = $state("");
  let busy = $state(false);
  let error = $state("");
  let chosen = $state<FoundServer | null>(null); // сервер стає клієнтом: чекає підтвердження
  let down = $state(false); // сервер не озвався хоча б раз
  let newer = $state(false);

  const WHY: Record<string, () => string> = {
    address: () => t("Це не схоже на адресу. Приклад: home-pc або 192.168.1.20."),
    unreachable: () => t("За цією адресою ніхто не відповідає. Перевірте, що сервер увімкнено й на ньому дозволено «Доступ із мережі»."),
    other: () => t("За цією адресою працює не Mozok."),
    self: () => t("Це адреса цього самого комп'ютера."),
    save: () => t("Не вдалося зберегти вибір."),
  };
  const say = (e: unknown) => WHY[String(e)]?.() ?? t("Не вдалося під'єднатись.");
  const isSelf = (s: FoundServer) => serving && s.name.toLowerCase() === mode.device.toLowerCase();

  async function look() {
    looking = true;
    servers = (await findServers().catch(() => [])).filter((s) => !isSelf(s));
    looking = false;
  }
  function find() {
    view = "find";
    error = "";
    look();
  }
  async function manual(e: Event) {
    e.preventDefault();
    if (!address.trim() || busy) return;
    busy = true;
    error = "";
    try {
      const s = await probeServer(address);
      if (isSelf(s)) throw "self";
      pick(s);
    } catch (err) {
      error = say(err);
    } finally {
      busy = false;
    }
  }
  function pick(s: FoundServer) {
    if (serving) chosen = s;
    else become(s);
  }
  async function become(s: FoundServer) {
    busy = true;
    error = "";
    try {
      // Ядро завершується саме й каже Home Assistant, що його вимкнули навмисно.
      if (serving) await shutdownCore(true).catch(() => {});
      await setRole("client", s.url, s.name);
      down = false;
      view = "wait";
      await loadMode();
      shell.setup = false;
      chosen = null;
    } catch (err) {
      error = say(err);
    } finally {
      busy = false;
    }
  }
  async function serve() {
    busy = true;
    error = "";
    try {
      await setRole("server");
      await loadMode();
      shell.setup = false;
    } catch (err) {
      error = say(err);
    } finally {
      busy = false;
    }
  }

  let trying = false;
  async function reach() {
    if (trying || mode.role !== "client") return;
    trying = true;
    try {
      const s = await probeServer(mode.url);
      newer = s.newer;
      if (!newer) await openServer();
      else if (upd.status === "idle") checkUpdate();
    } catch {
      down = true;
    } finally {
      trying = false;
    }
  }
  $effect(() => {
    if (view !== "wait") return;
    reach();
    const timer = setInterval(reach, 3000);
    return () => clearInterval(timer);
  });

  $effect(() => {
    if (serving) return; // значок показує стан дому
    const tooltip = view !== "wait" ? "Mozok"
      : `Mozok (${mode.name}): ` + (down ? t("сервер не відповідає") : t("з'єднуюсь…"));
    import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_tray", { tooltip, muted: false })).catch(() => {});
  });

  onMount(async () => {
    if (view === "find") look();
    if (serving) return;
    const visible = !mode.quiet || shell.setup;
    if (mode.role === "client") wearLook(mode.look);
    await applyPrefs();
    if (visible) {
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      await getCurrentWindow().show();
    }
  });
</script>

<div class={["wrap", { over: serving }]}>
  <div class="card glass-2 rise">
    <header>
      <Mark size={56} />
      <h1>Mozok</h1>
    </header>

    {#if chosen}
      <h2>{t("Зробити цей комп'ютер клієнтом?")}</h2>
      <p class="warn">{t("{name} перестане вести дім.", { name: mode.device })}</p>
      <ul>
        <li>{t("ядро, вартовий, завдання й бекапи на ньому зупиняться")}</li>
        <li>{t("Jarvis і всі агенти на ньому зупиняться")}</li>
        <li>{t("вікно показуватиме Mozok із сервера {name}", { name: chosen.name })}</li>
      </ul>
      <p class="muted small">{t("Дані лишаються на місці. Повернути роль сервера можна тут-таки.")}</p>
      <div class="row">
        <Button disabled={busy} onclick={() => (chosen = null)}>{t("Скасувати")}</Button>
        <Button kind="danger" {busy} onclick={() => become(chosen!)}>{t("Зупинити й стати клієнтом")}</Button>
      </div>
    {:else if view === "role"}
      <p class="muted">{t("Що робитиме цей комп'ютер?")}</p>
      <button class="pick" disabled={!mode.core || busy} onclick={serve}>
        <b>{t("Сервер")}</b>
        <span class="muted">{t("Веде дім: тут працюють ядро, вартовий, завдання й агенти.")}</span>
        {#if !mode.core}<span class="muted">{t("Ядро Mozok на цьому комп'ютері не встановлено.")}</span>{/if}
      </button>
      <button class="pick" disabled={busy} onclick={find}>
        <b>{t("Клієнт")}</b>
        <span class="muted">{t("Лише вікно до Mozok, який працює на іншому комп'ютері вашої мережі.")}</span>
      </button>
      {#if serving}<div class="row"><Button onclick={() => (shell.setup = false)}>{t("Скасувати")}</Button></div>{/if}
    {:else if view === "find"}
      <div class="head"><h2>{t("Сервери у вашій мережі")}</h2><Button busy={looking} onclick={look}>{t("Шукати ще")}</Button></div>
      {#each servers as s (s.url)}
        <button class="pick" disabled={busy} onclick={() => pick(s)}>
          <b>{s.name}</b><span class="muted num">{s.url.replace("http://", "").replace("/", "")}</span>
        </button>
      {:else}
        <p class="muted">{looking ? t("Шукаю…") : t("Нікого не знайдено. На сервері має бути ввімкнено Налаштування → Доступ із мережі. З іншої підмережі сервер не видно — введіть його адресу.")}</p>
      {/each}
      <form onsubmit={manual}>
        <label>
          <span>{t("Адреса сервера")}</span>
          <input bind:value={address} placeholder="home-pc" autocomplete="off" spellcheck="false" />
        </label>
        <Button kind="accent" {busy} disabled={!address.trim()}>{t("Під'єднати")}</Button>
      </form>
      <div class="row">
        <Button disabled={busy} onclick={() => (view = "role")}>{t("Назад")}</Button>
        {#if mode.role === "client"}
          <Button disabled={busy} onclick={() => { shell.setup = false; view = "wait"; }}>{t("Лишити {name}", { name: mode.name })}</Button>
        {/if}
      </div>
    {:else}
      <div class="state">
        <Dot state={newer ? "warn" : down ? "crit" : "unknown"} />
        <h2>{newer ? t("Сервер новіший за цей застосунок") : down ? t("Сервер {name} не відповідає", { name: mode.name }) : t("З'єднуюсь із {name}…", { name: mode.name })}</h2>
      </div>
      {#if newer}
        <p class="muted">{t("Оновіть Mozok на цьому комп'ютері, щоб відкрити сервер {name}.", { name: mode.name })}</p>
      {:else if down}
        <p class="muted">{t("Можливо, комп'ютер вимкнено, він перезавантажується або з Mozok на ньому вийшли. Пробую знову кожні кілька секунд.")}</p>
      {/if}
      <p class="muted small num selectable">{mode.url}</p>
      <div class="row">
        <Button onclick={find}>{t("Вибрати інший сервер")}</Button>
        {#if newer && upd.status === "available"}<Button kind="accent" onclick={installUpdate}>{t("Оновити й перезапустити")}</Button>{/if}
      </div>
    {/if}
    {#if error}<p class="err" role="alert">{error}</p>{/if}
  </div>
</div>

<style>
  .wrap { min-height: 100dvh; display: grid; place-items: center; padding: var(--s4); }
  .wrap.over { position: fixed; inset: 0; z-index: 50; overflow-y: auto; background: var(--scrim); backdrop-filter: blur(24px); }
  .card { width: min(460px, 100%); padding: var(--s6) var(--s5); border-radius: var(--r-l); display: grid; gap: var(--s4); }
  header { display: flex; align-items: center; gap: var(--s3); }
  h1 { font-size: var(--f-l); font-weight: 600; letter-spacing: -0.02em; margin: 0; }
  h2 { font-size: var(--f-m); font-weight: 600; margin: 0; }
  p, ul { margin: 0; }
  ul { padding-left: 1.2em; display: grid; gap: var(--s1); font-size: var(--f-s); }
  .small { font-size: var(--f-xs); }
  .warn { font-weight: 600; }
  .err { color: var(--crit); font-size: var(--f-s); }
  .head, .state { display: flex; align-items: center; gap: var(--s3); }
  .head { justify-content: space-between; }
  .pick {
    display: grid; gap: var(--s1); text-align: left; padding: var(--s3) var(--s4); border: 0; border-radius: var(--r-m);
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); transition: box-shadow var(--t-fast) var(--ease);
  }
  .pick:hover:not(:disabled), .pick:focus-visible { box-shadow: inset 0 0 0 2px var(--accent); }
  .pick:disabled { opacity: 0.6; }
  .pick span { font-size: var(--f-s); }
  form { display: flex; gap: var(--s2); align-items: end; }
  form :global(button) { min-height: 40px; }
  label { display: grid; gap: var(--s1); flex: 1; min-width: 0; }
  label span { font-size: var(--f-xs); color: var(--muted); }
  input {
    min-height: 40px; padding: var(--s2) var(--s4); border: 0; border-radius: var(--r-m); width: 100%;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
  }
  .row { display: flex; gap: var(--s2); flex-wrap: wrap; justify-content: flex-end; }
</style>
