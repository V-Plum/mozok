<script lang="ts">
  // Бекапи: стан копій, їхні налаштування (AH-179), запуск поза розкладом, перелік збереженого й відновлення в окрему теку.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { backupArchives, backupRestore, backupSnapshots, backups as loadBackups, backupsSet, core, home, isWeb, remote, jobAction, runAction, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, BackupRecord, BackupsInfo, BackupTarget } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";
  import BackupEditor from "./BackupEditor.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<BackupsInfo | null>(null);
  let logs = $state<Record<string, boolean>>({});
  let busy = $state<Record<string, boolean>>({});
  // Те, що можна відновити: знімок restic, архів або поточний стан дзеркала.
  type Copy = { id: string; time: number; bytes: number | null; note: string };
  let openFor = $state(""); // чий перелік розгорнуто
  let copies = $state<Copy[]>([]);
  let listing = $state("");
  let pick = $state<Copy | null>(null); // що відновлюємо
  let editing = $state(""); // id запису, «new» — нова копія
  let common = $state<string | null>(null); // спільні виключення в редакторі, по одному на рядок
  let saving = $state(false);
  let path = $state("");
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let lastRestore = "";
  let lastCheck = "";

  const canAct = $derived(!isWeb || core.web.can_act);
  // Додати чи змінити копію — це назвати теки й місце, куди вони поїдуть: лише вікно й пристрій із повним рівнем (AH-286).
  const canEdit = $derived(!isWeb || core.web.level === "full");

  function when(ts: number): string {
    const d = new Date(ts * 1000);
    const time = d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString()
      ? t("сьогодні о {t}", { t: time })
      : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", " + time;
  }
  function day(ts: number): string {
    return new Date(ts * 1000).toLocaleDateString(locale(), { day: "numeric", month: "long", year: "numeric" })
      + ", " + new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  }
  function age(h: number): string {
    return h < 1 ? t("щойно") : h < 48 ? t("{n} год тому", { n: Math.round(h) }) : t("{n} дн. тому", { n: Math.floor(h / 24) });
  }
  function gb(bytes: number | null): string {
    return bytes == null ? "" : t("{n} ГБ", { n: (bytes / 2 ** 30).toFixed(2) });
  }
  function meta(x: BackupTarget): string {
    const parts = [x.schedule];
    if (x.running) parts.push(t("виконується зараз"));
    else if (x.paused) parts.push(t("на паузі"));
    else if (x.next) parts.push(t("наступний {t}", { t: when(x.next) }));
    return parts.filter(Boolean).join(" · ");
  }

  const tone = (s: string) => (s === "ok" ? "var(--ok)" : s === "warn" ? "var(--warn)" : s === "crit" ? "var(--crit)" : "var(--unknown)");
  // Свіжість копії: повне кільце — щойно зроблена, порожнє — 50 годин (поріг вартового) і старша.
  const fresh = (x: BackupTarget) => (x.age_h == null ? null : Math.max(4, 100 * (1 - x.age_h / 50)));
  const okCount = $derived((info?.targets ?? []).filter((x) => x.state === "ok").length);

  async function refresh() {
    if (!core.online) return;
    try {
      info = await loadBackups();
      const r = info.restore;
      const key = r ? `${r.started}:${r.state}` : "";
      if (r && r.state !== "running" && lastRestore && key !== lastRestore) toast(r.ok === true, r.result);
      lastRestore = key;
      const c = info.check;
      const ckey = c ? `${c.started}:${c.state}` : "";
      if (c && c.state !== "running" && lastCheck && ckey !== lastCheck) toast(c.ok === true, c.result);
      lastCheck = ckey;
    } catch {}
  }
  const record = (id: string): BackupRecord | undefined => info?.records?.find((r) => r.id === id);
  async function toggleCopies(x: BackupTarget) {
    pick = null;
    path = "";
    if (openFor === x.id) {
      openFor = "";
      return;
    }
    if (x.type === "mirror") {
      copies = x.last_ok ? [{ id: "current", time: x.last_ok, bytes: null, note: t("поточний стан дзеркала") }] : [];
      pick = copies[0] ?? null;
      openFor = x.id;
      return;
    }
    listing = x.id;
    try {
      copies = x.has_archives
        ? (await backupArchives(x.id)).map((a) => ({ id: a.name, time: a.time, bytes: a.bytes, note: [a.name, gb(a.bytes)].join(" · ") }))
        : (await backupSnapshots(x.id)).map((s) => ({ id: s.id, time: s.time, bytes: s.bytes,
            note: [s.id, gb(s.bytes), s.files != null ? t("файлів: {n}", { n: s.files }) : ""].filter(Boolean).join(" · ") }));
      openFor = x.id;
    } catch (e) {
      toast(false, why(e, t("Не вдалося прочитати перелік копій: ядро не відповіло.")));
    } finally {
      listing = "";
    }
  }
  // Зміна, що послаблює захист: спершу наслідки, потім — назва копії власноруч.
  async function apply(body: Record<string, unknown>, title: string, target: string, done: string): Promise<void> {
    saving = true;
    try {
      const r = await backupsSet(body);
      if (r.reasons) {
        ask = {
          def: { id: "backups.settings", title, risk: "dangerous", target, running: false, summary: t("Захист стане слабшим:") + " " + r.reasons.join("; ") + "." },
          run: () => void apply({ ...body, confirmed: true }, title, target, done),
        };
        return;
      }
      info = r.info ?? info;
      editing = "";
      common = null;
      toast(true, done);
      void home().catch(() => {}); // перша копія додає розділ «Завдання», остання забирає
    } catch (e) {
      toast(false, why(e, t("Не вдалося зберегти: ядро не відповіло.")));
    } finally {
      saving = false;
    }
  }
  const save = (r: BackupRecord) => apply({ save: $state.snapshot(r) }, t("Зберегти зміни"), r.title, r.id ? t("Налаштування копії збережено.") : t("Копію додано. Перша — за розкладом або кнопкою «Зробити зараз»."));
  const remove = (r: BackupRecord) => apply({ delete: r.id }, t("Прибрати копію"), r.title, t("Копію прибрано з розкладу."));
  const saveCommon = () => apply({ exclude: (common ?? "").split("\n") }, t("Зберегти виключення"), t("усі копії"), t("Виключення збережено."));
  // Перевірка сховища restic: дія з реєстру ядра (та сама, яку агенти просять через MCP), рівень confirm.
  function checkRepo(x: BackupTarget) {
    ask = {
      def: { id: "backups.restic_check", title: t("Перевірити сховище"), risk: "confirm", target: x.title, running: false,
        summary: t("restic перечитає структуру сховища й перевірить, що знімки цілі. Нічого не змінює; триває кілька хвилин, копіювання в цей час не почнеться.") },
      run: async () => {
        const r = await runAction("backups.restic_check", true, { target: x.id });
        toast(r.ok, r.result);
        await refresh();
      },
    };
  }
  // Перевірка відновлення (AH-262): нічого не змінює, тож без підтвердження.
  let verifying = $state(false);
  async function verify(x: BackupTarget) {
    verifying = true;
    try {
      const r = await runAction("backups.verify", false, { target: x.id });
      toast(r.ok, r.result);
      await refresh();
    } catch (e) {
      toast(false, why(e, t("Не вдалося запустити перевірку.")));
    } finally {
      verifying = false;
    }
  }
  function fullDone() {
    ask = {
      def: { id: "backups.full_restore_done", title: t("Повне відновлення перевірено"), risk: "confirm", target: t("усі копії"), running: false,
        summary: t("Запише, що ви відновили все з копії на іншому комп'ютері. Нагадування повернеться за рік.") },
      run: async () => {
        try {
          const r = await runAction("backups.full_restore_done", true, {});
          toast(r.ok, r.result);
          await refresh();
        } catch (e) {
          toast(false, why(e, t("Не вдалося записати.")));
        }
      },
    };
  }
  function run(x: BackupTarget) {
    ask = {
      def: { id: x.job, title: t("Зробити копію зараз"), risk: "confirm", target: x.title, running: false,
        summary: t("Копіювання стартує поза розкладом і може тривати кілька хвилин. Наступний запуск за розкладом не зміниться.") },
      run: async () => {
        busy[x.id] = true;
        try {
          const r = await jobAction(x.job, { run: true, confirmed: true });
          toast(r.ok, r.result);
          await refresh();
        } catch (e) {
          toast(false, why(e, t("Ядро не відповіло.")));
        } finally {
          busy[x.id] = false;
        }
      },
    };
  }
  function restore() {
    const s = pick!;
    const what = path.trim();
    ask = {
      def: { id: "backups.restore", title: t("Відновити з копії"), risk: "dangerous", target: s.id, running: false,
        summary: (what ? t("«{p}» з копії від {d}", { p: what, d: day(s.time) }) : t("Уся копія від {d}", { d: day(s.time) }))
          + " " + t("буде відновлена в НОВУ теку в {root}. Робочу теку це не змінює. У відновленому є ключі й паролі — видаліть теку, коли вона стане не потрібна.", { root: info?.restore_root ?? "" }) },
      run: async () => {
        try {
          info = await backupRestore(openFor, s.id, what);
          lastRestore = info.restore ? `${info.restore.started}:${info.restore.state}` : "";
          pick = null;
          path = "";
        } catch (e) {
          toast(false, why(e, t("Не вдалося почати відновлення: ядро не відповіло.")));
        }
      },
    };
  }

  $effect(() => {
    void prefs.lang;
    refresh();
  });
  onMount(() => {
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  });
</script>

{#if info === null}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else}
  {#if info.verify?.full.due}
    <article class="card glass-2 rise banner">
      <div class="row">
        <Dot state="warn" size="s" />
        <div class="it">
          <span>{t("Час перевірити повне відновлення")}</span>
          <span class="muted">{t("Раз на рік варто відновити все з копії на іншому комп'ютері: щомісячна вибірка файлів не доводить, що з копії підніметься вся система.")}</span>
        </div>
        {#if canAct}<Button kind="ghost" onclick={fullDone}>{t("Позначити: перевірено")}</Button>{/if}
      </div>
    </article>
  {/if}
  {#if info.restore}
    <article class="card glass-2 rise banner">
      <div class="row">
        {#if info.restore.state === "running"}<span class="live"></span>{:else}<Dot state={info.restore.ok ? "ok" : "warn"} size="s" />{/if}
        <div class="it">
          <span>{info.restore.state === "running" ? t("Відновлюю знімок {id}…", { id: info.restore.snapshot }) : info.restore.ok ? t("Знімок {id} відновлено", { id: info.restore.snapshot }) : info.restore.state === "unknown" ? t("Знімок {id}: підсумок відновлення невідомий", { id: info.restore.snapshot }) : t("Знімок {id} відновити не вдалося", { id: info.restore.snapshot })}
            {#if info.restore.path}<span class="muted">· {info.restore.path}</span>{/if}</span>
          <span class="muted selectable">{info.restore.state === "running" || info.restore.ok ? info.restore.target : info.restore.result}</span>
          {#if info.restore.ok}<span class="muted">{info.restore.result}</span>{/if}
        </div>
      </div>
    </article>
  {/if}

  {#if info.targets.length}
    <article class="card glass-2 rise">
      <div class="row top">
        <div class="it"><h3>{okCount === info.targets.length ? t("Усі копії свіжі") : t("Свіжих копій: {a} з {b}", { a: okCount, b: info.targets.length })}</h3>
          <span class="muted">{t("кільце — свіжість копії: порожніє, коли копія задавніла")}</span></div>
        {#if canEdit && editing !== "new"}<Button onclick={() => (editing = "new")}>{t("Додати копію")}</Button>{/if}
      </div>
      <div class="tiles">
        {#each info.targets as x (x.id)}
          <div class="tile">
            <Ring value={fresh(x)} color={tone(x.state)} size={104} pulse={x.running}>
              <b class="num in-num">{x.age_h == null ? "—" : x.age_h < 48 ? Math.round(x.age_h) : Math.floor(x.age_h / 24)}<small>{x.age_h == null ? "" : x.age_h < 48 ? t("год") : t("дн.")}</small></b>
            </Ring>
            <b>{x.title}</b>
            <span class="muted num">{x.running ? t("виконується зараз") : x.paused ? t("на паузі") : x.next ? t("наступний {t}", { t: when(x.next) }) : x.schedule}</span>
          </div>
        {/each}
      </div>
    </article>
  {/if}

  {#if !info.targets.length && editing !== "new"}
    <article class="card glass-2 rise">
      <div class="row">
        <div class="it"><h3>{t("Копій ще немає")}</h3>
          <span class="muted">{t("Mozok може щодня складати архів, тримати дзеркало теки або вести історію версій через restic.")}</span></div>
        {#if canEdit}<Button kind="accent" onclick={() => (editing = "new")}>{t("Додати копію")}</Button>{/if}
      </div>
    </article>
  {/if}
  {#if editing === "new"}
    <article class="card glass-2 rise"><BackupEditor {info} {saving} onsave={save} oncancel={() => (editing = "")} /></article>
  {/if}

  {#each info.targets as x, n (x.id)}
    <article class="card glass-2 rise" style:--i={n}>
      <div class="row">
        {#if x.running}<span class="live" title={t("виконується зараз")}></span>{:else}<Dot state={x.state} size="s" />{/if}
        <div class="it">
          <h3 class="selectable">{x.title}</h3>
          <span class="num">{x.last_ok ? t("Остання вдала копія: {t} ({age})", { t: when(x.last_ok), age: age(x.age_h ?? 0) }) : t("Вдалих копій у журналі немає")}</span>
          {#if x.detail}<span class="muted selectable">{x.detail}</span>{/if}
          <span class="muted num">{meta(x)}</span>
          <span class="muted selectable">{x.where} · {x.keeps}</span>
          {#if x.checkable && x.check}
            <span class={["check", x.check.state === "running" || x.check.state === "unknown" ? "muted" : x.check.ok ? "good" : "bad"]}>
              {#if x.check.state === "running"}{t("Перевірка сховища триває з {t}…", { t: when(x.check.started) })}
              {:else}{t("Перевірка сховища {t}: {r}", { t: when(x.check.finished ?? x.check.started), r: x.check.result })}{/if}
            </span>
          {/if}
          {#if x.verify}
            <span class={["check", info.verify?.running ? "muted" : x.verify.bad || x.verify.stale ? "bad" : x.verify.last?.ok ? "good" : "muted"]}>
              {#if info.verify?.running}{t("Перевірка відновлення триває…")}
              {:else if x.verify.last && x.verify.last.ok === null}{t("Перевірка відновлення {t}: {r}", { t: when(x.verify.last.at), r: x.verify.last.result })}
              {:else if x.verify.last}{t("Відновлення перевірено {t}: {r}", { t: when(x.verify.last.at), r: x.verify.last.result })}
              {:else if x.verify.stale}{t("Відновлення з цієї копії не перевірялось {n} дн.", { n: x.verify.days })}
              {:else}{t("Відновлення з цієї копії ще не перевірялось: перша перевірка — за розкладом.")}{/if}
            </span>
          {/if}
        </div>
        {#if x.lines.length}
          <Button kind="ghost" onclick={() => (logs[x.id] = !logs[x.id])}>{logs[x.id] ? t("Сховати журнал") : t("Журнал")}</Button>
        {/if}
        {#if x.restorable || x.has_archives}
          <Button kind="ghost" busy={listing === x.id} disabled={x.type === "mirror" && !x.last_ok} onclick={() => toggleCopies(x)}>
            {openFor === x.id ? t("Сховати") : x.type === "mirror" ? t("Відновити…") : x.has_archives ? t("Архіви") : t("Знімки")}</Button>
        {/if}
        {#if x.checkable && canAct}
          <Button kind="ghost" busy={x.check?.state === "running"} disabled={x.running} onclick={() => checkRepo(x)}>{t("Перевірити")}</Button>
        {/if}
        {#if x.verify && canAct}
          <Button kind="ghost" busy={verifying || !!info.verify?.running} disabled={x.running || !x.last_ok} onclick={() => verify(x)}>{t("Перевірити відновлення")}</Button>
        {/if}
        {#if canEdit && record(x.id)}
          <Button kind="ghost" onclick={() => (editing = editing === x.id ? "" : x.id)}>{editing === x.id ? t("Згорнути") : t("Налаштувати")}</Button>
        {/if}
        {#if x.can_run && canAct}
          <Button busy={busy[x.id]} disabled={x.running} onclick={() => run(x)}>{t("Зробити зараз")}</Button>
        {/if}
      </div>
      {#if logs[x.id]}
        <pre class="selectable" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>{x.lines.join("\n")}</pre>
      {/if}
      {#if editing === x.id && record(x.id)}
        <div class="snaps" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
          <BackupEditor {info} rec={record(x.id)} {saving} onsave={save} onremove={remove} oncancel={() => (editing = "")} />
        </div>
      {/if}
      {#if openFor === x.id}
        <div class="snaps" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
          {#if copies.length === 0}
            <p class="muted">{t("Тут ще нічого немає.")}</p>
          {/if}
          <ul>
            {#each copies as s (s.id)}
              <li>
                <div class="row">
                  <div class="it">
                    <span class="num">{day(s.time)}</span>
                    <span class="muted num selectable">{s.note}</span>
                  </div>
                  {#if !remote() && x.restorable && x.type !== "mirror"}
                    <Button kind="ghost" onclick={() => { pick = pick?.id === s.id ? null : s; path = ""; }}>{pick?.id === s.id ? t("Скасувати") : t("Відновити…")}</Button>
                  {/if}
                </div>
                {#if pick?.id === s.id && !remote()}
                  <div class="restore" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
                    <span class="muted">{t("Що відновити: тека або файл у теці, що копіюється, наприклад «docs» чи «repo/scripts». Порожньо — усе.")}</span>
                    <div class="row">
                      <input type="text" bind:value={path} spellcheck="false" autocomplete="off" placeholder={t("усе")} aria-label={t("Що відновити")} />
                      <Button kind="accent" disabled={info.restore?.state === "running"} onclick={restore}>{t("Відновити в окрему теку")}</Button>
                    </div>
                  </div>
                {/if}
              </li>
            {/each}
          </ul>
          {#if remote()}<p class="muted foot">{t("Відновлення запускається лише у вікні застосунку на самому комп'ютері.")}</p>{/if}
        </div>
      {/if}
    </article>
  {/each}
  {#if info.records?.length}
    <article class="card glass-2 rise">
      <div class="row">
        <div class="it">
          <h3>{t("Чого не копіювати")}</h3>
          <span class="muted">{t("Спільне для всіх копій: кеші й те, що легко створити знову. Власні виключення — у налаштуваннях кожної копії.")}</span>
          {#if common === null}<span class="muted selectable">{info.exclude?.join(" · ") || t("нічого не виключено")}</span>{/if}
        </div>
        {#if canEdit && common === null}<Button kind="ghost" onclick={() => (common = (info?.exclude ?? []).join("\n"))}>{t("Змінити")}</Button>{/if}
      </div>
      {#if common !== null}
        <div class="restore" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
          <textarea bind:value={common} rows={Math.min(14, common.split("\n").length + 1)} spellcheck="false" aria-label={t("Чого не копіювати")}></textarea>
          <span class="muted">{t("По одному на рядок: назва теки чи файла, «*.розширення» або повний шлях.")}</span>
          <div class="row end"><Button kind="ghost" onclick={() => (common = null)}>{t("Скасувати")}</Button><Button kind="accent" busy={saving} onclick={saveCommon}>{t("Зберегти")}</Button></div>
        </div>
      {/if}
    </article>
  {/if}
  <p class="muted foot">{t("Копії за розкладом робить сам Mozok. Поки він закритий, копії не створюються, а пропущена надолужується після старту. Відновлення нічого не перезаписує — воно завжди йде в нову теку.")}</p>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => { const go = ask!.run; ask = null; go(); }} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); }
  .banner { box-shadow: inset 0 0 0 1px var(--accent); }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .row { display: flex; align-items: center; gap: var(--s3); }
  .card > .row { align-items: start; }
  .row.top { margin-bottom: var(--s4); }
  .card > .row > :global(.dot), .card > .row > .live { margin-top: 7px; }
  .it { flex: 1; display: grid; min-width: 0; gap: 2px; }
  .it .muted { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .live { width: 8px; height: 8px; margin: 0 1px; border-radius: 50%; background: var(--accent); color: var(--accent); animation: breathe 1.6s var(--ease) infinite; flex: none; }
  pre {
    margin: var(--s3) 0 0; padding: var(--s3) var(--s4); max-height: 260px; overflow: auto; border-radius: var(--r-s);
    background: rgb(var(--base) / 0.55); font: 12px/1.5 "Cascadia Mono", Consolas, monospace; white-space: pre-wrap; color: var(--muted);
  }
  .snaps { margin-top: var(--s3); padding-top: var(--s2); box-shadow: inset 0 1px 0 var(--line); }
  .check { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .check.good { color: var(--ok); }
  .check.bad { color: var(--warn); }
  .restore { display: grid; gap: var(--s2); padding: var(--s3) 0 var(--s2); }
  .restore .muted { font-size: var(--f-xs); }
  input {
    flex: 1; min-width: 0; min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
    user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  textarea {
    width: 100%; box-sizing: border-box; padding: var(--s2) var(--s3); border: 0; border-radius: var(--r-s); resize: vertical; background: var(--hover); color: var(--text);
    box-shadow: inset 0 0 0 1px var(--line); font: 12px/1.6 "Cascadia Mono", Consolas, monospace; user-select: text; -webkit-user-select: text;
  }
  textarea:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  .row.end { justify-content: flex-end; }
  .empty { padding: var(--s5); }
  .foot { font-size: var(--f-xs); padding: 0 var(--s2); }
  @media (max-width: 760px) { .row { flex-wrap: wrap; justify-content: flex-end; } .it { flex: 1 1 calc(100% - 40px); } }
</style>
