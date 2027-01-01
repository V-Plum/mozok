<script lang="ts">
  // Власна сторінка оболонки (AH-185): вибір ролі, пошук сервера, очікування з'єднання.
  import { onMount } from "svelte";
  import { shutdownCore } from "$lib/core.svelte";
  import { here, hereStart } from "$lib/here.svelte";
  import { t } from "$lib/i18n.svelte";
  import { applyPrefs, prefs, wearLook } from "$lib/prefs.svelte";
  import { findServers, loadMode, openServer, probeServer, setRole, shell, type FoundServer } from "$lib/shell.svelte";
  import { checkUpdate, installUpdate, upd } from "$lib/update.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Mark from "$lib/ui/Mark.svelte";
  import Here from "./Here.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  const mode = $derived(shell.mode!);
  const serving = $derived(mode.role === "server"); // зараз цей комп'ютер веде дім
  type View = "role" | "find" | "wait";
  let view = $state<View>(shell.mode?.role === "client" ? (!shell.setup ? "wait" : shell.mode.here ? "role" : "find") : "role");
  let servers = $state<FoundServer[]>([]);
  let looking = $state(false);
  let address = $state("");
  let busy = $state(false);
  let error = $state("");
  let chosen = $state<FoundServer | null>(null); // сервер стає клієнтом: чекає підтвердження
  let down = $state(false); // сервер не озвався хоча б раз
  let newer = $state(false);
  let refused = $state(""); // сервер відповідає, але сертифікат не той (key), не збігається час (clock) або шифрування зникло (plain)

  const WHY: Record<string, () => string> = {
    address: () => t("Це не схоже на адресу. Приклад: home-pc або 192.168.1.20."),
    unreachable: () => t("За цією адресою ніхто не відповідає. Перевірте, що сервер увімкнено й на ньому дозволено «Доступ із мережі»."),
    other: () => t("За цією адресою працює не Mozok."),
    key: () => t("Ключ сервера не збігається з тим, який запам'ятав цей комп'ютер."),
    plain: () => t("Сервер відповідає без шифрування."),
    clock: () => t("Сертифікат сервера ще або вже не діє. Перевірте дату й час на обох комп'ютерах."),
    self: () => t("Це адреса цього самого комп'ютера."),
    save: () => t("Не вдалося зберегти вибір."),
  };
  const isHere = $derived(!!mode.here && mode.url.startsWith("https://127.0.0.1:")); // вікно служби на цьому ж комп'ютері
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
      const s = await probeServer(address, true);
      if (isSelf(s)) throw "self";
      chosen = s;
    } catch (err) {
      error = say(err);
    } finally {
      busy = false;
    }
  }
  /** Підтвердження завжди: людина бачить або ключ сервера, або що шифрування немає. Із переліку: ключ сервера дає лише пряме знайомство, відповідь на пошук його не містить. */
  async function pick(s: FoundServer) {
    busy = true;
    error = "";
    try {
      chosen = await probeServer(s.url, true);
    } catch (err) {
      error = say(err);
    } finally {
      busy = false;
    }
  }
  async function become(s: FoundServer) {
    busy = true;
    error = "";
    try {
      // Ядро завершується саме й каже Home Assistant, що його вимкнули навмисно.
      if (serving) await shutdownCore(true).catch(() => {});
      await setRole("client", s.url, s.name, s.key);
      down = false;
      refused = "";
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
  let opened = 0; // коли востаннє відкривали сторінку сервера
  async function reach() {
    if (trying || mode.role !== "client") return;
    trying = true;
    try {
      const s = await probeServer(mode.url);
      refused = "";
      newer = s.newer;
      // Сервер навчився шифрувати: далі лише https і лише з цим ключем. Якщо сторінка ще не передала оболонці всіх
      // налаштувань (вікно було закрите під час оновлення сервера), раз відкриваємо її за старою адресою.
      if (s.url !== mode.url && (!s.plain || mode.look.includes('"autoUpdate"'))) {
        await setRole("client", s.url, mode.name, s.key);
        await loadMode();
      }
      // Попереднє завантаження ще може тривати, а друге поверх нього його скасовує.
      if (!newer && Date.now() - opened > 10_000) {
        opened = Date.now();
        await openServer();
      } else if (newer && upd.status === "idle") checkUpdate();
    } catch (e) {
      refused = e === "key" || e === "clock" || e === "plain" ? String(e) : "";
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
    if (mode.role === "client") {
      wearLook(mode.look);
      prefs.startHidden = !!mode.start_hidden; // applyPrefs поверне це оболонці: сторінка сервера ще має його прочитати
    }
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
      <h2>{serving ? t("Зробити цей комп'ютер клієнтом?") : t("Під'єднатись до {name}?", { name: chosen.name })}</h2>
      {#if chosen.key}
        <div class="key">
          <span class="muted small">{t("Ключ сервера {name}", { name: chosen.name })}</span>
          <span class="num selectable">{chosen.key}</span>
          <span class="muted small">{t("Звірте його з ключем, який показує Mozok на сервері: Налаштування → Доступ із мережі. Якщо вони різні, не під'єднуйтесь: замість сервера відповідає хтось інший.")}</span>
        </div>
      {:else}
        <p class="key">{t("З'єднання буде без шифрування: на сервері Mozok, який його ще не вміє, або замість сервера відповідає хтось інший. Хто слухає домашню мережу, зможе перехопити ключ цього комп'ютера. Краще спершу оновити Mozok на сервері.")}</p>
      {/if}
      {#if serving}
      <p class="warn">{t("{name} перестане вести дім.", { name: mode.device })}</p>
      <ul>
        <li>{t("ядро, вартовий, завдання й бекапи на ньому зупиняться")}</li>
        <li>{t("Помічник і всі агенти на ньому зупиняться")}</li>
        <li>{t("вікно показуватиме Mozok із сервера {name}", { name: chosen.name })}</li>
      </ul>
      <p class="muted small">{t("Дані лишаються на місці. Повернути роль сервера можна тут-таки.")}</p>
      {/if}
      <div class="row">
        <Button disabled={busy} onclick={() => (chosen = null)}>{t("Скасувати")}</Button>
        {#if serving}<Button kind="danger" {busy} onclick={() => become(chosen!)}>{t("Зупинити й стати клієнтом")}</Button>
        {:else}<Button kind="accent" {busy} onclick={() => become(chosen!)}>{chosen.key ? t("Ключ збігається, під'єднати") : t("Під'єднати без шифрування")}</Button>{/if}
      </div>
    {:else if here.step}
      <Here />
    {:else if view === "role" && mode.here}
      <p class="muted">{t("Де працює Mozok?")}</p>
      <button class="pick" disabled={busy || (!mode.here.service && !mode.here.package)} onclick={hereStart}>
        <b>{t("На цьому комп'ютері")}</b>
        <span class="muted">{mode.here.service ? t("Mozok {version} уже встановлено. Увійти як власник за паролем адміністратора.", { version: mode.here.service })
          : mode.here.package ? t("Встановити його тут: він вестиме дім у фоні, навіть коли вікно закрите. Потрібен пароль адміністратора.")
          : t("Тут його не встановлено. Як це зробити — у docs/LINUX.md.")}</span>
      </button>
      <button class="pick" disabled={busy} onclick={find}>
        <b>{t("На іншому")}</b>
        <span class="muted">{t("Лише вікно до Mozok, який працює на іншому комп'ютері вашої мережі.")}</span>
      </button>
      {#if here.error}<p class="err" role="alert">{here.error}</p>{/if}
      {#if mode.role === "client"}<div class="row"><Button disabled={busy} onclick={() => { shell.setup = false; view = "wait"; }}>{t("Лишити {name}", { name: mode.name })}</Button></div>{/if}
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
          <b>{s.name}</b><span class="muted num">{s.url.replace(/^https?:\/\//, "").replace("/", "")}</span>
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
        <Dot state={newer || refused ? "warn" : down ? "crit" : "unknown"} />
        <h2>{newer ? t("Сервер новіший за цей застосунок") : refused === "key" ? t("Ключ сервера {name} змінився", { name: mode.name }) : refused === "plain" ? t("Сервер {name} більше не шифрує з'єднання", { name: mode.name }) : refused ? t("Сервер {name} не пройшов перевірку", { name: mode.name }) : down ? t("Сервер {name} не відповідає", { name: mode.name }) : t("З'єднуюсь із {name}…", { name: mode.name })}</h2>
      </div>
      {#if newer}
        <p class="muted">{t("Оновіть Mozok на цьому комп'ютері, щоб відкрити сервер {name}.", { name: mode.name })}
          {#if mode.here}{isHere ? t("Команда в терміналі: sudo mozok update.") : t("Нову версію вікна беруть зі сторінки випусків: github.com/V-Plum/mozok/releases, файл mozok-desktop_amd64.deb.")}{/if}</p>
      {:else if refused === "key"}
        <p class="muted">{t("Mozok не відкриває його: на цій адресі може бути інший комп'ютер. Якщо Mozok на сервері перевстановили або створили новий сертифікат, виберіть сервер заново й звірте ключ.")}</p>
      {:else if refused === "plain"}
        <p class="muted">{t("Так буває, коли на сервері повернули старішу версію Mozok. Оновіть його — і вікно відкриється само. Якщо версію ви не повертали, на цій адресі може відповідати інший комп'ютер.")}</p>
      {:else if refused}
        <p class="muted">{say(refused)}</p>
      {:else if down && isHere}
        <p class="muted">{t("Служба Mozok на цьому комп'ютері не працює або ще запускається. Її стан: systemctl status mozok. Пробую знову кожні кілька секунд.")}</p>
      {:else if down}
        <p class="muted">{t("Можливо, комп'ютер вимкнено, він перезавантажується або з Mozok на ньому вийшли. Пробую знову кожні кілька секунд.")}</p>
      {/if}
      <p class="muted small num selectable">{mode.url}</p>
      <div class="row">
        <Button onclick={() => (mode.here ? (view = "role") : find())}>{t("Вибрати інший сервер")}</Button>
        {#if refused === "plain"}<Button {busy} onclick={() => pick({ name: mode.name, url: mode.url.replace(/^https/, "http"), key: "", newer: false })}>{t("Під'єднати без шифрування")}</Button>{/if}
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
  .key { display: grid; gap: var(--s1); padding: var(--s3) var(--s4); border-radius: var(--r-m); background: var(--hover); }
  .key .num { font-size: var(--f-m); font-weight: 600; letter-spacing: 0.04em; }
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
