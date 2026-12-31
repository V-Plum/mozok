<script lang="ts">
  // Завдання: пастки, скрипти за розкладом і постійні служби. Стан — від ядра, раз на 5 секунд.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { core, jobAction, jobLog, jobs as loadJobs, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, Job } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Stack from "$lib/ui/charts/Stack.svelte";
  import Timeline from "$lib/ui/charts/Timeline.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let list = $state<Job[] | null>(null);
  let logs = $state<Record<string, string>>({}); // відкриті журнали
  let busy = $state<Record<string, boolean>>({});
  let ask = $state<{ def: ActionDef; body: { run?: boolean; paused?: boolean; confirmed?: boolean }; id: string } | null>(null);

  const SECTIONS = [
    { id: "trap", title: () => t("Пастки") },
    { id: "schedule", title: () => t("За розкладом") },
    { id: "service", title: () => t("Працюють постійно") },
  ] as const;

  const sections = $derived(
    SECTIONS.map((s) => ({ ...s, items: (list ?? []).filter((j) => j.category === s.id) })).filter((s) => s.items.length),
  );

  let now = $state(Date.now() / 1000);
  const hhmm = (ts: number) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  const marks = $derived((list ?? []).filter((j) => j.next && !j.paused && j.category !== "service")
    .map((j) => ({ key: j.id, t: j.next as number, label: j.title, tone: j.state === "warn" || j.state === "crit" ? j.state : undefined })));
  const soon = $derived(marks.filter((m) => m.t >= now && m.t <= now + 86400).sort((a, b) => a.t - b.t)[0]);
  const mix = $derived.by(() => {
    const all = list ?? [], n = (f: (j: Job) => boolean) => all.filter(f).length;
    return [
      { key: "ok", label: t("гаразд"), value: n((j) => !j.paused && j.state === "ok"), color: "var(--ok)" },
      { key: "warn", label: t("потребують уваги"), value: n((j) => !j.paused && (j.state === "warn" || j.state === "crit")), color: "var(--warn)" },
      { key: "paused", label: t("на паузі"), value: n((j) => j.paused), color: "var(--unknown)" },
      { key: "none", label: t("ще не запускались"), value: n((j) => !j.paused && j.state !== "ok" && j.state !== "warn" && j.state !== "crit"), color: "var(--line-strong, var(--line))" },
    ];
  });

  function when(ts: number | null): string {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const time = d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString()
      ? time
      : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", " + time;
  }
  function took(ms: number | null): string {
    if (ms == null) return "";
    return ms < 1000 ? t("{n} мс", { n: ms }) : t("{n} с", { n: (ms / 1000).toFixed(1) });
  }
  function meta(j: Job): string {
    const parts = [j.schedule];
    if (j.running) parts.push(t("виконується зараз"));
    else if (j.kind === "service") { if (j.alive && j.last) parts.push(t("працює з {t}", { t: when(j.last) })); }
    else if (j.last) parts.push(t("останній запуск {t}", { t: when(j.last) }) + (j.last_ms != null ? ` (${took(j.last_ms)})` : ""));
    if (j.result && j.result !== "ok" && !j.running) parts.push(j.result);
    if (j.catch_up) parts.push(t("пропущений запуск буде надолужено"));
    if (j.mode === "wintask") parts.push(t("веде Планувальник Windows"));
    if (j.paused) parts.push(j.kind === "service" ? t("зупинено") : t("на паузі"));
    else if (j.next && j.category !== "service") parts.push(t("наступний {t}", { t: when(j.next) }));
    return parts.filter(Boolean).join(" · ");
  }

  async function refresh() {
    if (!core.online) return;
    try {
      list = await loadJobs();
      now = Date.now() / 1000;
      for (const id of Object.keys(logs)) logs[id] = await jobLog(id);
    } catch {}
  }
  async function send(id: string, body: { run?: boolean; paused?: boolean; confirmed?: boolean }) {
    ask = null;
    busy[id] = true;
    try {
      const r = await jobAction(id, body);
      if (r.jobs) list = r.jobs;
      toast(r.ok, r.result);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy[id] = false;
    }
  }
  function run(j: Job) {
    const body = { run: true, confirmed: true };
    if (j.risk === "safe") return send(j.id, body);
    if (j.kind === "service") {
      ask = { id: j.id, body, def: { id: j.id, title: t("Перезапустити службу"), risk: "confirm", target: j.title, running: false,
        summary: t("Службу буде зупинено й запущено знову. Поки вона стартує, її дані не збираються.") } };
      return;
    }
    ask = { id: j.id, body, def: { id: j.id, title: t("Запустити зараз"), risk: "confirm", target: j.title, running: false,
      summary: j.kind === "wintask" ? t("Задача Планувальника Windows стартує поза розкладом. Наступний запуск за розкладом не зміниться.")
                                    : t("Завдання стартує поза розкладом.") } };
  }
  function pause(j: Job) {
    const body = { paused: !j.paused };
    if (j.paused || j.category === "trap") return send(j.id, body);
    if (j.kind === "service") {
      ask = { id: j.id, body, def: { id: j.id, title: t("Зупинити службу"), risk: "confirm", target: j.title, running: false,
        summary: t("Служба не працюватиме, поки ви її не ввімкнете. Про зупинку система не нагадує.") } };
      return;
    }
    ask = { id: j.id, body, def: { id: j.id, title: t("Поставити на паузу"), risk: "confirm", target: j.title, running: false,
      summary: t("Завдання не запускатиметься, поки ви його не ввімкнете. Про паузу система не нагадує.") } };
  }
  async function toggleLog(id: string) {
    if (id in logs) {
      delete logs[id];
      return;
    }
    try {
      logs[id] = await jobLog(id);
    } catch {
      toast(false, t("Ядро не відповіло."));
    }
  }

  $effect(() => {
    void prefs.lang; // мову змінено — перечитати назви від ядра
    refresh();
  });
  onMount(() => {
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  });
</script>

{#if list === null}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else}
  {#if !list.length}
    <article class="card glass-2 rise sum">
      <h3>{t("Завдань ще немає")}</h3>
      <p class="muted">{t("Тут буде все, що Mozok запускає за розкладом: копії, скрипти з налаштувань і завдання плагінів, з журналом кожного запуску. Найпростіше почати з копії на сторінці «Бекапи».")}</p>
    </article>
  {:else}
  <article class="card glass-2 rise sum">
    <h3>{t("Завдань: {n}", { n: list.length })}</h3>
    <div class="summary">
      <Stack parts={mix} label={t("Стан завдань")} />
      <Timeline {marks} t0={now} span={86400} format={hhmm} label={t("Запуски на найближчу добу")}
                caption={soon ? t("найближчий запуск о {t}: {x}", { t: hhmm(soon.t), x: soon.label }) : t("на найближчу добу запусків немає")} />
    </div>
  </article>
  {/if}

  {#each sections as s, n (s.id)}
      <article class="card glass-2 rise" style:--i={n}>
        <h3>{s.title()}</h3>
        <ul>
          {#each s.items as j (j.id)}
            <li class={{ paused: j.paused }}>
              <div class="row">
                {#if j.running || (j.kind === "service" && j.alive)}<span class="live" title={j.running ? t("виконується зараз") : t("працює")}></span>{:else}<Dot state={j.state} size="s" />{/if}
                <div class="it">
                  <span class="selectable">{j.title}</span>
                  <span class="muted num">{meta(j)}</span>
                  {#if j.summary}<span class="muted sum">{j.summary}</span>{/if}
                </div>
                {#if j.has_log}
                  <Button kind="ghost" onclick={() => toggleLog(j.id)}>{j.id in logs ? t("Сховати журнал") : t("Журнал")}</Button>
                {/if}
                <Button kind="ghost" busy={busy[j.id]} onclick={() => pause(j)}>{j.paused ? t("Увімкнути") : j.kind === "service" ? t("Зупинити") : t("Пауза")}</Button>
                <span class="slot">{#if j.can_run}<Button busy={busy[j.id]} disabled={j.running} onclick={() => run(j)}>{j.kind === "service" ? t("Перезапустити") : t("Запустити")}</Button>{/if}</span>
              </div>
              {#if j.id in logs}
                <pre class="selectable" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>{logs[j.id] || t("Журнал порожній: завдання ще не запускалось.")}</pre>
              {/if}
            </li>
          {/each}
        </ul>
      </article>
  {/each}
  {#if list.length}<p class="muted foot">{t("Завдання й служби запускаються без вікон і працюють, поки працює Mozok. Пропущений запуск надолужується після старту.")}{#if (list ?? []).some((j) => j.mode === "wintask")} {t("Те, що ще веде Планувальник Windows, позначено в рядку.")}{/if}</p>{/if}
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => send(ask!.id, ask!.body)} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4) var(--s4) var(--s2); }
  .slot { min-width: 96px; display: flex; justify-content: flex-end; flex: none; }
  .card.sum { padding-bottom: var(--s4); }
  h3 { margin: 0 0 var(--s2); font-size: var(--f-m); font-weight: 600; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: var(--s3) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .row { display: flex; align-items: center; gap: var(--s3); }
  .it { flex: 1; display: grid; min-width: 0; gap: 1px; }
  .it .muted { font-size: var(--f-xs); }
  .sum { opacity: 0.85; }
  li.paused .it > :first-child { color: var(--muted); }
  /* виконується: точка акценту, що м'яко пульсує */
  .live { width: 8px; height: 8px; margin: 0 1px; border-radius: 50%; background: var(--accent); color: var(--accent); animation: breathe 1.6s var(--ease) infinite; }
  pre {
    margin: var(--s3) 0 0; padding: var(--s3) var(--s4); max-height: 260px; overflow: auto; border-radius: var(--r-s);
    background: rgb(var(--base) / 0.55); font: 12px/1.5 "Cascadia Mono", Consolas, monospace; white-space: pre-wrap; color: var(--muted);
  }
  .empty { padding: var(--s5); }
  .foot { font-size: var(--f-xs); padding: 0 var(--s2); }
  /* вузький екран: назва на всю ширину, кнопки рядком нижче */
  @media (max-width: 760px) { .row { flex-wrap: wrap; justify-content: flex-end; } .it { flex: 1 1 calc(100% - 40px); } }
</style>
