<script lang="ts">
  import { copyText } from "$lib/menu";
  // Налаштування → Доступ із мережі. У вікні застосунку — керування; у браузері — лише «цей пристрій».
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { core, isWeb, logout, setWebAccess, webAccess, webCode, webSession, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { push, pushOff } from "$lib/push.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, WebAccessInfo, WebSession } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<WebAccessInfo | null>(null);
  let busy = $state(false);
  let now = $state(Date.now() / 1000);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  type Level = NonNullable<WebSession["level"]>;
  let pick = $state<Level | null>(null); // рівень для наступного коду; null — той, що пропонує ядро
  const level = $derived<Level>(pick ?? info?.default_level ?? "view");
  const levelOf = (s: WebSession): Level => s.level ?? (s.can_act ? "full" : "view");
  const LEVELS = $derived<[Level, string][]>([["view", t("Перегляд")], ["act", t("Дії")], ["full", t("Повний")], ["ask", t("Запитання")]]);
  const ABOUT = $derived<Record<Level, string>>({
    view: t("Бачить стан дому, журнал, копії й оновлення. Нічого не запускає; розмов і терміналів агентів не бачить."),
    act: t("Ще й запускає дії, оновлення й завдання, ставить паузи, додає захист від агентів і схвалює їхні запити — щоразу окремо. Розмов і терміналів агентів не бачить; «завжди дозволяти» й зняття захисту лишаються повному рівню."),
    full: t("Усе, що й вікно Mozok: розмови, доручення й термінал агентів — тобто командний рядок цього комп'ютера. Лише для ваших власних пристроїв."),
    ask: t("Для Home Assistant: стан Mozok для сенсорів і запитання до агента. Агент відповідає в окремій розмові: бачить дім, але не має ні команд, ні файлів, і про кожну дію питає у вікні Mozok. Сторінок Mozok такий пристрій не відкриває."),
  });

  const left = $derived(info?.code ? Math.max(0, Math.round(info.code.until - now)) : 0);
  // Адреси за IP і за ім'ям комп'ютера (ім'я працює, якщо домашня мережа його знає).
  const urls = $derived(info ? [...info.urls, info.named_url ?? `http://${info.host.toLowerCase()}:${info.port}`] : []);
  function copy(u: string) {
    copyText(u).then(
      () => toast(true, t("Адресу скопійовано.")),
      () => toast(false, t("Не вдалося скопіювати.")),
    );
  }

  function when(ts: number): string {
    const d = new Date(ts * 1000);
    const time = d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString()
      ? time
      : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", " + time;
  }
  function mmss(sec: number): string {
    return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
  }

  async function act(fn: () => Promise<WebAccessInfo>, done?: string) {
    ask = null;
    busy = true;
    try {
      info = await fn();
      if (done) toast(true, done);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  function toggle(on: boolean) {
    if (!info || on === info.enabled) return;
    if (on) {
      ask = {
        def: { id: "web.enable", title: t("Увімкнути доступ із мережі"), risk: "confirm", running: false,
          target: t("порт {p}", { p: info.port }),
          summary: t("Mozok стане видно пристроям домашньої мережі за адресою цього комп'ютера. Увійти зможе лише пристрій із кодом із цього вікна; що йому дозволено, ви обираєте, коли видаєте код. Повний рівень — це й термінал агентів, тобто повний доступ до комп'ютера.") },
        run: () => act(() => setWebAccess({ enabled: true })),
      };
    } else act(() => setWebAccess({ enabled: false }), t("Доступ із мережі вимкнено. Під'єднані пристрої втратили зв'язок."));
  }
  function revoke(s: WebSession) {
    ask = {
      def: { id: "web.revoke", title: t("Відкликати пристрій"), risk: "confirm", running: false, target: s.name,
        summary: t("Пристрій одразу втратить доступ. Щоб повернутись, йому знадобиться новий код.") },
      run: () => act(() => webSession(s.id, { revoke: true }), t("Пристрій відкликано.")),
    };
  }
  // Код повного рівня — це командний рядок цього комп'ютера для того, хто його введе: таке не видають одним клацанням.
  function issue() {
    if (level !== "full") return void act(() => webCode(level));
    ask = {
      def: { id: "web.code", title: t("Видати код повного рівня"), risk: "dangerous", running: false, target: t("Новий пристрій"),
        summary: ABOUT.full + " " + t("Небезпечні завдання, секрети й керування доступом лишаються тільки у вікні застосунку.") },
      run: () => act(() => webCode("full")),
    };
  }
  // Шифрування (AH-187): HTTP — свідомий вибір; вимкнути його можна, коли жоден пристрій ним не ходить або власник згоден.
  const inClear = $derived(info?.sessions.filter((s) => s.secure === false).map((s) => s.name) ?? []);
  const caUrl = $derived(info ? `${urls[0] ?? ""}/mozok-ca.crt` : "");
  let certHelp = $state(false);
  function plain(on: boolean) {
    if (!info?.tls || on === info.tls.plain) return;
    ask = {
      def: on
        ? { id: "web.plain", title: t("Приймати з'єднання без шифрування"), risk: "dangerous", running: false, target: t("порт {p}", { p: info.port }),
            summary: t("Хто слухає домашню мережу, зможе прочитати сторінки Mozok і перехопити ключ пристрою, а з ключем повного рівня — керувати цим комп'ютером.") }
        : { id: "web.plain", title: t("Приймати лише зашифровані з'єднання"), risk: "confirm", running: false, target: t("порт {p}", { p: info.port }),
            summary: t("Браузери перейдуть на https самі й попередять про сертифікат, доки його не додано на пристрій; вигляд і мову в них доведеться вибрати ще раз. Клієнти Mozok, старіші за шифрування, і агенти, під'єднані за адресою http, зв'язок втратять, доки їх не оновити.")
              + (inClear.length ? " " + t("Зараз без шифрування ходять: {names}.", { names: inClear.join(", ") }) : "") },
      run: () => act(() => setWebAccess({ plain: on })),
    };
  }
  function renew() {
    ask = {
      def: { id: "web.tls", title: t("Створити новий сертифікат"), risk: "dangerous", running: false, target: info?.host ?? "",
        summary: t("Потрібно, якщо комп'ютер перейменовано або ключ міг потрапити до чужих. Клієнти Mozok попросять під'єднатись заново й звірити новий ключ, а на телефони й у браузери сертифікат доведеться додати ще раз; старий із пристроїв приберіть.") },
      run: () => act(() => setWebAccess({ renew_tls: true }), t("Створено новий сертифікат.")),
    };
  }
  /** Від'єднатись самому: спершу прибрати й підписку на сповіщення з браузера. */
  async function leave() {
    if (push.on) await pushOff().catch(() => {});
    await logout();
  }
  // Що звужує права: з повного — будь-куди, з дій — до перегляду. «Запитання» осторонь: сторінок не бачить, зате питає агента.
  const narrower = (was: Level, to: Level) => was === "full" || (was === "act" && to === "view");
  const GIVE = $derived<Record<Level, string>>({ view: t("Дозволити перегляд"), act: t("Дозволити дії"), full: t("Дати повний рівень"), ask: t("Дозволити запитання до агента") });
  function allow(s: WebSession, to: Level) {
    const was = levelOf(s);
    if (to === was) return;
    if (narrower(was, to)) return void act(() => webSession(s.id, { level: to })); // звузити можна без запитань
    ask = {
      def: { id: "web.allow", title: GIVE[to], risk: to === "full" ? "dangerous" : "confirm", running: false, target: s.name,
        summary: ABOUT[to] + " " + t("Небезпечні завдання, секрети й керування доступом лишаються тільки у вікні застосунку.") },
      run: () => act(() => webSession(s.id, { level: to })),
    };
  }

  async function refresh() {
    if (isWeb || !core.online) return;
    try {
      info = await webAccess();
    } catch {}
  }
  onMount(() => {
    refresh();
    const slow = setInterval(refresh, 5000);
    const tick = setInterval(() => (now = Date.now() / 1000), 1000);
    return () => { clearInterval(slow); clearInterval(tick); };
  });
</script>

{#if isWeb}
  <article class="card glass-2 rise form">
    <h3>{t("Цей пристрій")}</h3>
    <div class="field">
      <span>{core.web.name}
        <span class="muted">· {core.web.level === "full" ? t("повний рівень") : core.web.can_act ? t("перегляд і дії") : t("лише перегляд")}</span>
      </span>
      <Button onclick={leave}>{t("Від'єднати")}</Button>
    </div>
    <p class="muted">
      {core.web.level === "full"
        ? t("Небезпечні завдання, токен Telegram і керування доступом — лише у вікні застосунку на комп'ютері {host}.", { host: core.web.host })
        : core.web.can_act
          ? t("Розмови й термінал агентів цьому пристрою закриті. Дати повний рівень можна у вікні застосунку на комп'ютері {host}: Налаштування → Доступ із мережі.", { host: core.web.host })
          : t("Дозволити дії з цього пристрою можна у вікні застосунку на комп'ютері {host}: Налаштування → Доступ із мережі.", { host: core.web.host })}
    </p>
  </article>
{:else if info}
  <article class="card glass-2 rise form" style:--i={3}>
    <h3>{t("Доступ із мережі")}</h3>
    <div class="field"><span>{t("Відкривати Mozok у браузері з інших пристроїв удома")}</span>
      <Seg value={info.enabled} label={t("Доступ із мережі")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]}
           onchange={(v: boolean) => toggle(v)} />
    </div>
    <div class="field top">
      <span>{t("Адреса для браузера")}
        <span class="muted hint">{info.enabled ? t("натисніть, щоб скопіювати") : t("запрацює, коли ввімкнете доступ")}</span>
      </span>
      <div class={["urls", { idle: !info.enabled }]}>
        {#each urls as u (u)}
          <button class="url selectable" title={t("Скопіювати")} onclick={() => copy(u)}>{u}</button>
        {/each}
        {#if info.urls.length === 0}<span class="muted">{t("Комп'ютер не має адреси в локальній мережі.")}</span>{/if}
      </div>
    </div>
    {#if info.changed?.includes("settings")}
      <p class="err">{t("Налаштування доступу з мережі змінено не через Mozok, тому доступ вимкнено. Якщо він потрібен, увімкніть його заново.")}
        <Button kind="ghost" {busy} onclick={() => act(() => setWebAccess({ accept: "settings" }))}>{t("Переглянуто, лишити вимкненим")}</Button></p>
    {/if}
    {#if info.changed?.includes("sessions")}
      <p class="err">{t("Перелік під'єднаних пристроїв змінено не через Mozok (або відновлено зі старої копії), тому жоден пристрій із нього не має доступу. Під'єднайте потрібні пристрої заново.")}
        <Button kind="ghost" {busy} onclick={() => act(() => setWebAccess({ accept: "sessions" }))}>{t("Переглянуто, почати перелік заново")}</Button></p>
    {/if}
    {#if info.tls?.changed}
      <p class="err">{t("Налаштування шифрування змінено не через Mozok, тому з'єднання без шифрування вимкнено. Якщо вони потрібні, дозвольте їх заново.")}
        <Button kind="ghost" {busy} onclick={() => act(() => setWebAccess({ accept: "tls" }))}>{t("Переглянуто")}</Button></p>
    {/if}
    {#if info.enabled}
      <div transition:slide={{ duration: prefs.motion ? 180 : 0 }} class="inner">
        {#if info.error}
          <p class="err">{info.error}</p>
        {:else if !info.listening}
          <p class="muted">{t("Відкриваю порт…")}</p>
        {/if}

        <div class="field">
          {#if info.code && left > 0}
            <span>{t("Код під'єднання")} <span class="muted num">· {LEVELS.find((l) => l[0] === (info?.code?.level ?? "view"))?.[1]} · {t("діє ще {t}", { t: mmss(left) })}</span></span>
            <span class="code num selectable">{info.code.code.slice(0, 3)} {info.code.code.slice(3)}</span>
          {:else}
            <span>{t("Новий пристрій")}<span class="muted hint">{t("Код діє 5 хвилин і підходить для одного пристрою.")}</span></span>
            <div class="row">
              <Seg value={level} label={t("Рівень нового пристрою")} options={LEVELS} onchange={(v: Level) => (pick = v)} />
              <Button kind="accent" {busy} onclick={issue}>{t("Під'єднати пристрій")}</Button>
            </div>
          {/if}
        </div>
        {#if !(info.code && left > 0)}<p class="muted">{ABOUT[level]}</p>{/if}

        <h4>{t("Під'єднані пристрої")}</h4>
        {#if info.sessions.length === 0}
          <p class="muted">{t("Поки жодного.")}</p>
        {:else}
          <ul>
            {#each info.sessions as s (s.id)}
              <li>
                <Dot state={now - s.seen < 60 ? "ok" : "unknown"} size="s" />
                <div class="it">
                  <span class="selectable">{s.name}</span>
                  <span class="muted num">{s.ip} · {t("востаннє {t}", { t: when(s.seen) })}{s.secure === false ? " · " + t("без шифрування") : ""}{s.push ? " · " + t("отримує сповіщення") : ""}</span>
                </div>
                <Seg value={levelOf(s)} label={t("Права пристрою")} options={LEVELS} onchange={(v: Level) => allow(s, v)} />
                <Button kind="ghost" onclick={() => revoke(s)}>{t("Відкликати")}</Button>
              </li>
            {/each}
          </ul>
        {/if}
        {#if info.tls}
          <h4>{t("Шифрування")}</h4>
          {#if info.tls.error && info.tls.error !== info.error}<p class="err">{info.tls.error}</p>{/if}
          {#if info.tls.key}
            <div class="field">
              <span>{t("Ключ цього сервера")}<span class="muted hint">{t("Mozok на іншому комп'ютері покаже його під час під'єднання: ключі мають збігатися.")}</span></span>
              <span class="num selectable">{info.tls.key}</span>
            </div>
          {/if}
          <div class="field"><span>{t("З'єднання без шифрування")}
              <span class="muted hint">{info.tls.plain ? t("Приймаються разом із зашифрованими. Їх може прочитати кожен, хто слухає домашню мережу.") : t("Не приймаються: сторінка сама переходить на https.")}</span></span>
            <Seg value={info.tls.plain} label={t("З'єднання без шифрування")} options={[[true, t("Дозволено")], [false, t("Заборонено")]]} onchange={plain} />
          </div>
          {#if info.tls.on}
            <div class="field"><span>{t("Попередження браузера")}<span class="muted hint">{t("Браузер не знає цього сертифіката й попереджає, доки ви не додасте його на пристрій.")}</span></span>
              <Button kind="ghost" onclick={() => (certHelp = !certHelp)}>{certHelp ? t("Згорнути") : t("Як додати")}</Button>
            </div>
            {#if certHelp}
              <div class="help" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
                <p>{t("Відкрийте на пристрої цю адресу — він завантажить сертифікат:")} <button class="url selectable" title={t("Скопіювати")} onclick={() => copy(caUrl)}>{caUrl}</button></p>
                <ul class="steps">
                  <li><b>iPhone, iPad:</b> {t("відкрийте адресу в Safari й дозвольте завантаження; Налаштування → Профіль завантажено → Встановити; потім Основні → Про пристрій → Довіра сертифікатам → увімкніть Mozok.")}</li>
                  <li><b>Android:</b> {t("Налаштування → Безпека → Шифрування й облікові дані → Встановити сертифікат → Сертифікат ЦС, виберіть завантажений файл.")}</li>
                  <li><b>Windows:</b> {t("відкрийте файл → Встановити сертифікат → Поточний користувач → Довірені кореневі центри сертифікації.")}</li>
                </ul>
                <p class="muted">{t("Перед встановленням звірте початок відбитка SHA-256 із ключем цього сервера. Сертифікат діє лише для імен цього комп'ютера й адрес домашньої мережі. Приберіть його з пристрою, якщо перестанете користуватись Mozok.")}</p>
                {#if !info.tls.named}<p class="muted">{t("Комп'ютер перейменовано після створення сертифіката: за новим ім'ям браузер попереджатиме, за IP-адресою — ні.")}</p>{/if}
              </div>
            {/if}
          {/if}
          <div class="field"><span>{t("Сертифікат сервера")}<span class="muted hint">{t("Поновлюється сам. Новий потрібен, якщо комп'ютер перейменовано або ключ міг потрапити до чужих.")}</span></span>
            <Button kind="ghost" {busy} onclick={renew}>{t("Створити новий")}</Button>
          </div>
        {/if}
        <p class="muted">
          {t("Лише домашня мережа: не відкривайте цей порт в інтернет. Ззовні заходьте через VPN.")}
        </p>
      </div>
    {:else}
      <p class="muted">{t("Вимкнено: Mozok доступний лише у цьому вікні.")}</p>
    {/if}
  </article>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => { ask = null; refresh(); }} />
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form, .inner { display: grid; gap: var(--s3); }
  .form { padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  h4 { margin: var(--s2) 0 0; font-size: var(--f-s); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .field.top { align-items: start; }
  .urls { display: grid; gap: var(--s1); justify-items: end; }
  .urls.idle { opacity: 0.6; }
  .url {
    border: 0; padding: 2px var(--s3); border-radius: 999px; background: var(--hover); color: var(--text);
    font-family: "Cascadia Mono", Consolas, monospace; font-size: var(--f-s);
    transition: background var(--t-fast) var(--ease);
  }
  .url:hover { background: var(--accent-soft); }
  .hint { display: block; font-size: var(--f-xs); }
  .code { font-size: 26px; font-weight: 600; letter-spacing: 0.12em; }
  .err { color: var(--crit); }
  ul { list-style: none; margin: 0; padding: 0; }
  li { display: flex; align-items: center; gap: var(--s3); padding: var(--s2) 0; flex-wrap: wrap; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .help { display: grid; gap: var(--s3); padding: var(--s3) var(--s4); border-radius: var(--r-m); background: var(--hover); justify-items: start; }
  .help p { margin: 0; }
  .steps { display: grid; gap: var(--s2); }
  .steps li { display: block; padding: 0; box-shadow: none; }
  .it { flex: 1; display: grid; min-width: 140px; }
  .it .muted { font-size: var(--f-xs); }
</style>
