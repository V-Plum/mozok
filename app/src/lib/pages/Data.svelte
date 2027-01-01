<script lang="ts">
  // Дані (AH-160): модель будинку, колектор поведінки і його база. Читання, перевірка моделі, пауза колектора.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { core, isWeb, remote, runAction, why } from "$lib/core.svelte";
  import {
    dataCollector, dataCollectorPause, dataEntities, dataExport, dataHeat, dataModel, dataModelCheck, dataModelRegenerate, dataPatterns, dataSettings, dataSettingsApply, dataSettingsTry, dataSlice, dataStore, dataVerify, dataZone,
  } from "$lib/data";
  import { locale, t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type {
    ActionDef, CollectorInfo, CollectorPatch, CollectorPlan, CollectorSettings, CollectorTunables, HeatInfo, ModelDiffItem, ModelEntity, ModelInfo,
    ModelZone, PatternsInfo, SliceInfo, StoreExport, StoreInfo, ZoneEntity,
  } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Bars from "$lib/ui/charts/Bars.svelte";
  import Heat from "$lib/ui/charts/Heat.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";
  import Stack from "$lib/ui/charts/Stack.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  // Вкладку тримає сторінка-власник: перемикач стоїть у рядку заголовка, а не окремим рядком.
  let { toast, start = "", tab = $bindable("model") }: {
    toast: (ok: boolean, text: string) => void; start?: string; tab?: "model" | "collector" | "store";
  } = $props();
  $effect(() => {
    if (start === "model" || start === "collector" || start === "store") tab = start;
  });
  let model = $state<ModelInfo | null>(null);
  let ents = $state<{ total: number; items: ModelEntity[] } | null>(null);
  let q = $state("");
  let zone = $state("");
  let role = $state("");
  let open = $state(""); // розгорнута група розбіжностей
  let busy = $state("");
  let col = $state<CollectorInfo | null>(null);
  let store = $state<StoreInfo | null>(null);
  let dim = $state<"role" | "zone" | "entity" | "hour" | "domain">("role");
  let hours = $state<"24" | "168" | "720">("24");
  let cut = $state<SliceInfo | null>(null);
  let cutBusy = $state(false);
  let pats = $state<PatternsInfo | null>(null);
  let withAuto = $state(false);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let heat = $state<HeatInfo | null>(null);
  // AH-172
  let zinfo = $state<ModelZone | null>(null); // розгорнута зона: пристрої й сутності
  let devOpen = $state("");
  let sets = $state<CollectorSettings | null>(null);
  let draft = $state<CollectorTunables | null>(null);
  let newDomain = $state("");
  let cutZone = $state("");
  let cutRole = $state("");
  let grow = $state<"30" | "90">("30");
  let exported = $state<StoreExport | null>(null);

  const canAct = $derived(!isWeb || core.web.can_act);
  const areas = $derived((model?.floors ?? []).flatMap((f) => f.areas));
  const tel = $derived(col?.telemetry ?? {});
  const hourMax = $derived(Math.max(1, ...(col?.hourly ?? []).map((x) => x.n)));
  const VIZ = ["var(--viz-1)", "var(--viz-2)", "var(--viz-3)"];
  const roleParts = $derived.by(() => {
    const all = Object.entries(model?.totals.roles ?? {}).sort((a, b) => b[1] - a[1]);
    const top = all.slice(0, 3).map(([r, n], i) => ({ key: r, label: roleName(r), value: n, color: VIZ[i] }));
    const rest = all.slice(3).reduce((a, [, n]) => a + n, 0);
    return rest ? [...top, { key: "_rest", label: t("решта ролей: {n}", { n: all.length - 3 }), value: rest, color: "var(--unknown)" }] : top;
  });
  const pres = $derived(model?.presence ?? null);
  const presAll = $derived(pres ? pres.ok + pres.unavailable + pres.missing : 0);
  const skips = $derived((tel.skips && typeof tel.skips === "object" ? tel.skips : {}) as Record<string, number>);
  const flow = $derived.by(() => {
    const got = Number(tel.events_in ?? 0), wr = Number(tel.written ?? 0), sk = Number(tel.skip_scope ?? 0);
    const band = Number(tel.skip_band ?? 0), dup = Number(tel.skip_dup ?? 0);
    // Записане рахується разом із подіями камер і дозаповненим з історії, яких у «отримано» немає, — тому решта не від'ємна.
    return [
      { key: "w", label: t("записано"), value: wr, color: "var(--viz-1)" },
      { key: "b", label: t("відсіяно: зміна менша за поріг"), value: band, color: "var(--viz-2)" },
      { key: "d", label: t("відсіяно: повтор того самого стану"), value: dup, color: "var(--viz-3)" },
      { key: "s", label: t("відсіяно: поза скоупом збору"), value: sk, color: "var(--unknown)" },
      { key: "o", label: t("інше: без значення або ще в буфері"), value: Math.max(0, got - wr - sk - band - dup), color: "var(--line-strong, var(--line))" },
    ].filter((x) => x.value > 0 || x.key === "w");
  });
  const SKIPS: Record<string, () => string> = {
    adaptive_lighting: () => t("службові перемикачі Adaptive Lighting"), registry: () => t("реєстр Home Assistant ще не завантажився"),
    phone: () => t("телефони мешканців"), excluded: () => t("власні сутності Mozok і виключені вручну"), domain: () => t("тип сутності не збирається"),
    noise: () => t("лічильники об'єктів і службові значення"), internal: () => t("внутрішні датчики пристроїв"),
    numeric: () => t("числові датчики, які пишуться деінде"), no_value: () => t("стан недоступний або не число"), other: () => t("інше"),
  };
  const skipRows = $derived(Object.entries(skips).sort((a, b) => b[1] - a[1]));
  const skipMax = $derived(Math.max(1, ...skipRows.map((x) => x[1])));
  const BANDS: Record<string, () => string> = {
    temperature: () => t("Температура, °"), humidity: () => t("Вологість, %"), atmospheric_pressure: () => t("Тиск"), battery: () => t("Батарея, %"),
  };
  const patch = $derived.by(() => {
    const out: Partial<CollectorTunables> = {};
    if (!sets || !draft) return out;
    const cur = sets.current, same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
    if (!same([...draft.roles].sort(), cur.roles)) out.roles = [...draft.roles].sort();
    if (!same([...draft.extra_domains].sort(), cur.extra_domains)) out.extra_domains = [...draft.extra_domains].sort();
    if (draft.retention_days !== cur.retention_days) out.retention_days = draft.retention_days;
    if (!same(draft.bands, cur.bands)) out.bands = draft.bands;
    return out;
  });
  const dirty = $derived(Object.keys(patch).length > 0);
  const domains = $derived(sets && draft ? [...new Set([...sets.domains_known, ...draft.extra_domains])].sort() : []);
  const growDays = $derived((store?.days ?? []).slice(0, -1).slice(-Number(grow)));
  const dayName = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
  const cutMax = $derived(Math.max(1, ...(cut?.top ?? []).map((x) => x.count)));

  const ROLES: Record<string, () => string> = {
    lights: () => t("Світло"), switches: () => t("Вимикачі"), presence_motion: () => t("Присутність і рух"), covers: () => t("Штори й ворота"),
    climate: () => t("Клімат"), energy: () => t("Енергія"), environment: () => t("Середовище"), battery: () => t("Батареї"), media: () => t("Медіа"),
    sensors_other: () => t("Інші датчики"), binary_sensors_other: () => t("Інші двійкові датчики"), device_settings: () => t("Налаштування пристроїв"),
    safety_sensors: () => t("Датчики безпеки"), person: () => t("Людина"), tracker: () => t("Трекер"),
    frigate_object: () => t("Об'єкти з камер"), openings: () => t("Двері й вікна"), cameras: () => t("Камери"), locks: () => t("Замки"), people: () => t("Люди"),
  };
  const roleName = (r: string | null | undefined) => (r ? (ROLES[r]?.() ?? r) : t("без ролі"));
  const KINDS: Record<string, () => string> = {
    room: () => t("кімната"), outdoor: () => t("надворі"), virtual: () => t("умовна зона"), mobile_asset: () => t("рухомий об'єкт"),
  };
  const RISKS: Record<string, () => string> = { elevated: () => t("підвищений"), critical: () => t("критичний"), high: () => t("високий") };
  const kindName = (k: string) => KINDS[k]?.() ?? k;
  const riskName = (r: string) => RISKS[r]?.() ?? r;
  const haDot = (h: ZoneEntity["ha"]) => (h === "ok" ? "ok" : h === "missing" ? "crit" : h === "unavailable" ? "warn" : "unknown");
  function worst(list: ZoneEntity[]): "ok" | "warn" | "crit" | "unknown" {
    if (!list.length) return "unknown";
    return list.some((e) => e.ha === "missing") ? "crit" : list.some((e) => e.ha === "unavailable") ? "warn" : list.every((e) => e.ha === "ok") ? "ok" : "unknown";
  }
  const zoneName = (z: string | null | undefined) => (z ? (areas.find((a) => a.id === z)?.name ?? z) : t("без зони"));
  const num = (n: unknown) => (typeof n === "number" ? n.toLocaleString(locale()) : "—");

  function size(b: number | null | undefined): string {
    if (b == null) return "—";
    if (b >= 1e9) return t("{n} ГБ", { n: (b / 1e9).toFixed(1) });
    if (b >= 1e6) return t("{n} МБ", { n: (b / 1e6).toFixed(1) });
    return t("{n} КБ", { n: Math.max(1, Math.round(b / 1e3)) });
  }
  function stamp(ts: number): string {
    return new Date(ts * 1000).toLocaleString(locale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  function hh(ts: number): string {
    return new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  }
  function keyName(k: string | null): string {
    if (dim === "role") return roleName(k);
    if (dim === "zone") return zoneName(k);
    if (dim === "hour" && k) {
      // година в сторі — UTC; показуємо місцеву
      const d = new Date();
      d.setUTCHours(Number(k), 0, 0, 0);
      return d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    }
    return k ?? "—";
  }
  function lag(s: number): string {
    return s < 90 ? t("{n} с", { n: Math.round(s) }) : t("{n} хв", { n: Math.round(s / 60) });
  }

  async function loadModel() {
    try {
      model = await dataModel();
    } catch {}
  }
  async function loadEnts() {
    try {
      ents = await dataEntities(q, zone, role);
    } catch {}
  }
  async function loadCollector() {
    try {
      col = await dataCollector();
    } catch {}
    if (!sets || !dirty) loadSettings();
  }
  function copy(x: CollectorTunables): CollectorTunables {
    return { roles: [...x.roles], extra_domains: [...x.extra_domains], retention_days: x.retention_days, bands: { ...x.bands } };
  }
  async function loadSettings() {
    try {
      const x = await dataSettings();
      if (!sets || !dirty) draft = copy(x.current);
      sets = x;
    } catch {}
  }
  function flip(list: string[], v: string): string[] {
    return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
  }
  function addDomain() {
    const v = newDomain.trim().toLowerCase();
    if (!draft || !/^[a-z0-9_]{1,40}$/.test(v)) return toast(false, t("Тип сутності — як у Home Assistant: малі латинські літери, цифри й підкреслення."));
    if (!draft.extra_domains.includes(v)) draft.extra_domains = [...draft.extra_domains, v];
    newDomain = "";
  }
  function applied(r: { settings: CollectorSettings; collector: CollectorInfo }) {
    sets = r.settings;
    col = r.collector;
    draft = copy(r.settings.current);
    toast(true, t("Налаштування збору збережено; діють одразу."));
  }
  function planDialog(p: CollectorPatch, plan: CollectorPlan) {
    const danger = plan.risk === "dangerous";
    const purge = plan.purge;
    ask = {
      def: {
        id: "data.collector_settings", risk: plan.risk === "safe" ? "confirm" : plan.risk, running: false,
        title: danger ? t("Скоротити термін зберігання") : t("Зберегти налаштування збору"),
        target: danger ? String(plan.retention.now) : plan.dropped.map((x) => ROLES[x]?.() ?? x).join(", "),
        summary: [
          plan.dropped.length ? t("Події цих ролей і типів перестануть записуватись. Уже зібране лишається в базі.") : "",
          danger ? t("Термін зберігання зміниться з {a} до {b} днів.", { a: plan.retention.was ?? "—", b: plan.retention.now ?? "—" }) : "",
          danger && purge ? (purge.files
            ? t("Під час найближчого щогодинного обслуговування колектор сам видалить файли, старші за новий термін: {n} з {m}, {s}. Повернути їх можна буде лише з бекапу.", { n: purge.files, m: purge.of_files, s: size(purge.bytes) })
            : t("Зараз файлів, старших за новий термін, немає; надалі старша історія видалятиметься сама.")) : "",
          danger ? t("Щоб підтвердити, введіть новий термін цифрами.") : "",
        ].filter(Boolean).join(" "),
      },
      run: async () => {
        busy = "settings";
        try {
          applied(await dataSettingsApply(p, plan));
        } catch (e) {
          toast(false, why(e, t("Ядро не відповіло.")));
        } finally {
          busy = "";
        }
      },
    };
  }
  async function saveSettings(p: CollectorPatch = patch) {
    busy = "settings";
    try {
      const r = await dataSettingsTry(p);
      if ("applied" in r) applied(r.applied);
      else planDialog(p, r.plan);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function loadStore() {
    try {
      store = await dataStore();
      heat = await dataHeat(7);
    } catch {}
    if (!model) loadModel(); // назви зон і ролей для фільтрів зрізу
  }
  async function verify() {
    busy = "verify";
    try {
      const v = await dataVerify();
      if (store) store.verified = v;
      toast(v.ok, v.ok ? t("Файли бази цілі: {n}.", { n: v.files }) : t("Пошкоджених файлів: {n}.", { n: v.bad.length }));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function doExport(format: "csv" | "parquet") {
    busy = "export-" + format;
    try {
      exported = await dataExport(Number(hours), cutZone, cutRole, format);
      toast(true, t("Збережено записів: {n}.", { n: num(exported.records) }));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function loadZone(id: string) {
    devOpen = "";
    if (!id) return void (zinfo = null);
    try {
      const z = await dataZone(id);
      if (zone === id) zinfo = z;
    } catch {
      zinfo = null;
    }
  }
  async function loadCut() {
    cutBusy = true;
    try {
      cut = await dataSlice(dim, Number(hours), cutZone, cutRole);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      cutBusy = false;
    }
  }
  async function loadPatterns(refresh = false) {
    busy = "patterns";
    try {
      pats = await dataPatterns(168, withAuto, refresh);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  async function checkModel() {
    busy = "check";
    try {
      model = await dataModelCheck();
      toast(true, model.check?.total ? t("Розбіжностей із Home Assistant: {n}", { n: model.check.total }) : t("Модель збігається з Home Assistant."));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  function regenerate() {
    ask = {
      def: { id: "data.model_regenerate", title: t("Перегенерувати модель"), risk: "confirm", target: model?.root ?? "", running: false,
        summary: t("Файли зон буде переписано з реєстрів Home Assistant: пристрої й сутності — заново, а вписане вручну (ризики, типи зон, нотатки) генератор зберігає. Home Assistant лише читається. Перед цим варто зберегти незбережені зміни в теці моделі.") },
      run: async () => {
        busy = "regen";
        try {
          model = await dataModelRegenerate();
          toast(true, t("Модель перегенеровано."));
          loadEnts();
        } catch (e) {
          toast(false, why(e, t("Ядро не відповіло.")));
        } finally {
          busy = "";
        }
      },
    };
  }
  async function setPause(on: boolean) {
    busy = "pause";
    try {
      col = await dataCollectorPause(on);
      toast(true, on ? t("Колектор на паузі.") : t("Колектор знову збирає події."));
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = "";
    }
  }
  function pause() {
    ask = {
      def: { id: "data.collector_pause", title: t("Поставити колектор на паузу"), risk: "confirm", target: t("Колектор подій"), running: false,
        summary: t("Колектор перестане записувати події дому. Після зняття паузи пропущене дозаповниться з історії Home Assistant, якщо пауза тривала до 12 годин; довша пауза лишиться в даних розривом. Наявні дані пауза не чіпає.") },
      run: () => setPause(true),
    };
  }

  function restartCollector() {
    ask = {
      def: { id: "collector.restart", title: t("Перезапустити колектор"), risk: "confirm", target: t("Колектор подій"), running: false,
        summary: t("Процес колектора запише буфер, завершиться й стартує знову. Пропущене за цей час він дочитає з історії Home Assistant.") },
      run: async () => {
        busy = "restart";
        const r = await runAction("collector.restart", true);
        busy = "";
        toast(r.ok, r.result);
        loadCollector();
      },
    };
  }

  let timer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    void q; void zone; void role; // пошук із невеликою затримкою
    clearTimeout(timer);
    timer = setTimeout(loadEnts, 250);
  });
  $effect(() => {
    void dim; void hours; void cutZone; void cutRole;
    if (tab === "store") loadCut();
  });
  $effect(() => {
    void prefs.lang;
    if (core.online && tab === "model") loadZone(zone);
  });
  $effect(() => {
    void prefs.lang;
    if (!core.online) return;
    if (tab === "model") loadModel();
    else if (tab === "collector") loadCollector();
    else loadStore();
  });
  onMount(() => {
    const iv = setInterval(() => {
      if (!core.online) return;
      if (tab === "collector") loadCollector();
      else if (tab === "store") loadStore();
    }, 15000);
    return () => clearInterval(iv);
  });
</script>

{#snippet diffGroup(id: string, title: string, list: ModelDiffItem[])}
  {#if list.length}
    <li>
      <div class="row">
        <div class="it"><span>{title}</span><span class="muted num">{list.length}</span></div>
        <Button kind="ghost" onclick={() => (open = open === id ? "" : id)}>{open === id ? t("Сховати") : t("Показати")}</Button>
      </div>
      {#if open === id}
        <ul class="sub" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
          {#each list.slice(0, 300) as x (x.id)}
            <li class="ent">
              <span class="selectable">{x.name || x.id}</span>
              <span class="muted selectable">{x.id} · {x.was !== undefined ? (id === "moved" ? `${zoneName(x.was)} → ${zoneName(x.now)}` : `${roleName(x.was)} → ${roleName(x.now)}`) : `${zoneName(x.zone)} · ${roleName(x.role)}`}</span>
            </li>
          {/each}
          {#if list.length > 300}<li class="muted">{t("…і ще {n}", { n: list.length - 300 })}</li>{/if}
        </ul>
      {/if}
    </li>
  {/if}
{/snippet}


{#if tab === "model"}
  {#if model === null}
    <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
  {:else if !model.available}
    <article class="card glass-2 rise"><h3>{t("Моделі будинку ще немає")}</h3>
      <p class="muted">{t("Модель розповідає агентам, що де стоїть: кімнати, пристрої, їхні ролі. Її файли мають лежати в теці {p}.", { p: model.root })}</p></article>
  {:else}
    <article class="card glass-2 rise head">
      <div class="row">
        <Dot state={!model.check ? "unknown" : model.check.total ? "warn" : "ok"} />
        <div class="it">
          <h3>{t("Зон: {a} · пристроїв: {d} · сутностей: {e}", { a: num(model.totals.areas), d: num(model.totals.devices), e: num(model.totals.entities) })}</h3>
          <span class="muted num">
            {[model.changed ? t("файли змінено {t}", { t: stamp(model.changed) }) : "",
              model.check ? (model.check.total ? t("перевірено {t}: розбіжностей {n}", { t: stamp(model.check.at), n: model.check.total }) : t("перевірено {t}: збігається з Home Assistant", { t: stamp(model.check.at) })) : t("із Home Assistant ще не звіряли")].filter(Boolean).join(" · ")}
          </span>
        </div>
        {#if canAct}
          <Button busy={busy === "check"} disabled={!!busy || model.busy} onclick={checkModel}>{t("Перевірити модель")}</Button>
        {/if}
      </div>
    </article>

    <article class="card glass-2 rise pad" style:--i={1}>
      <h3>{t("Склад моделі")}</h3>
      <div class={["summary", { two: pres && presAll }]}>
        {#if pres && presAll}
          <div class="tile">
            <Ring value={(pres.ok / presAll) * 100} color={pres.missing ? "var(--warn)" : "var(--ok)"} size={112}>
              <b class="num in-num">{Math.round((pres.ok / presAll) * 100)}<small>%</small></b>
            </Ring>
            <b>{t("на зв'язку")}</b>
            <span class="muted num">{t("недоступних: {a} · зниклих: {b}", { a: num(pres.unavailable), b: num(pres.missing) })}</span>
          </div>
        {/if}
        <Stack parts={roleParts} format={num} label={t("Сутності за ролями")} thick={16} />
      </div>
    </article>

    {#if model.check?.total}
      <article class="card glass-2 rise" style:--i={1}>
        <h3>{t("Розбіжності з Home Assistant")}</h3>
        <ul>
          {@render diffGroup("added", t("Є в Home Assistant, немає в моделі"), model.check.added)}
          {@render diffGroup("removed", t("Є в моделі, немає в Home Assistant"), model.check.removed)}
          {@render diffGroup("moved", t("Перейшли в іншу зону"), model.check.moved)}
          {@render diffGroup("rerole", t("Змінили роль"), model.check.rerole)}
          {#if model.check.areas_new.length || model.check.areas_gone.length}
            <li><div class="it"><span>{t("Зони")}</span>
              <span class="muted selectable">{[model.check.areas_new.length ? t("нові: {x}", { x: model.check.areas_new.join(", ") }) : "", model.check.areas_gone.length ? t("зникли: {x}", { x: model.check.areas_gone.join(", ") }) : ""].filter(Boolean).join(" · ")}</span></div></li>
          {/if}
          <li>
            <div class="row">
              <div class="it"><span>{t("Оновити модель із Home Assistant")}</span>
                <span class="muted">{t("пристроїв додасться {a}, зникне {b}; вписане вручну збережеться", { a: model.check.devices_added, b: model.check.devices_removed })}</span></div>
              {#if canAct}<Button kind="accent" busy={busy === "regen"} disabled={!!busy || model.busy} onclick={regenerate}>{t("Перегенерувати")}</Button>{/if}
            </div>
          </li>
        </ul>
      </article>
    {/if}

    <article class="card glass-2 rise" style:--i={2}>
      <h3>{t("Зони")}</h3>
      {#each model.floors as f (f.id)}
        <div class="floor muted">{f.name || t("Поза поверхами")}</div>
        <div class="chips">
          {#each f.areas as a (a.id)}
            <button class={["chip", { on: zone === a.id, risky: a.risk && a.risk !== "normal" }]} onclick={() => (zone = zone === a.id ? "" : a.id)}
                    title={[a.kind, a.risk && a.risk !== "normal" ? t("ризик: {r}", { r: a.risk }) : "", t("пристроїв: {n}", { n: a.devices })].filter(Boolean).join(" · ")}>
              {a.name}<span class="num">{a.entities}</span>
            </button>
          {/each}
        </div>
      {/each}
      {#if zone && zinfo?.id === zone}
        <div class="tree" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
          <div class="row">
            <div class="it"><span><b>{zinfo.name}</b></span>
              <span class="muted">{[zinfo.kind ? kindName(zinfo.kind) : "", zinfo.risk && zinfo.risk !== "normal" ? t("ризик: {r}", { r: riskName(zinfo.risk) }) : "", t("пристроїв: {n}", { n: zinfo.devices.length })].filter(Boolean).join(" · ")}</span></div>
          </div>
          <ul class="devs">
            {#each [...zinfo.devices, ...(zinfo.loose.length ? [{ name: "", model: "", entities: zinfo.loose }] : [])] as dv, i (i)}
              <li>
                <button class="dev" aria-expanded={devOpen === String(i)} disabled={!dv.entities.length} onclick={() => (devOpen = devOpen === String(i) ? "" : String(i))}>
                  <Dot state={worst(dv.entities)} size="s" />
                  <span class="selectable">{dv.name || t("Сутності без пристрою")}</span>
                  <span class="muted">{[dv.model, t("сутностей: {n}", { n: dv.entities.length })].filter(Boolean).join(" · ")}</span>
                </button>
                {#if devOpen === String(i)}
                  <ul class="sub" transition:slide={{ duration: prefs.motion ? 160 : 0 }}>
                    {#each dv.entities as e (e.id)}
                      <li class="leaf">
                        <Dot state={haDot(e.ha)} size="s" />
                        <div class="it"><span class="selectable">{e.name || e.id}</span>
                          <span class="muted selectable">{e.id} · {roleName(e.role)}{e.ha === "missing" ? " · " + t("у Home Assistant такої немає") : e.ha === "unavailable" ? " · " + t("зараз недоступна") : ""}</span></div>
                      </li>
                    {/each}
                  </ul>
                {/if}
              </li>
            {/each}
          </ul>
        </div>
      {/if}
    </article>

    <article class="card glass-2 rise" style:--i={3}>
      <h3>{t("Сутності")}</h3>
      <div class="filters">
        <input bind:value={q} placeholder={t("пошук: назва, id чи пристрій")} spellcheck="false" />
        <select bind:value={zone} aria-label={t("Зона")}>
          <option value="">{t("усі зони")}</option>
          {#each areas as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
        </select>
        <select bind:value={role} aria-label={t("Роль")}>
          <option value="">{t("усі ролі")}</option>
          {#each Object.entries(model.totals.roles ?? {}) as [r, n] (r)}<option value={r}>{roleName(r)} · {n}</option>{/each}
        </select>
      </div>
      {#if ents}
        <ul class="list">
          {#each ents.items as e (e.id)}
            <li class="row">
              <Dot state={e.ha === "ok" ? "ok" : e.ha === "missing" ? "crit" : e.ha === "unavailable" ? "warn" : "unknown"} size="s" />
              <div class="it">
                <span class="selectable">{e.name || e.id}</span>
                <span class="muted selectable">{e.id} · {e.zone_name} · {roleName(e.role)}{e.ha === "missing" ? " · " + t("у Home Assistant такої немає") : e.ha === "unavailable" ? " · " + t("зараз недоступна") : ""}</span>
              </div>
            </li>
          {/each}
        </ul>
        <p class="muted foot">{ents.total > ents.items.length ? t("Показано {a} з {b} — уточніть пошук.", { a: ents.items.length, b: ents.total }) : t("Усього: {n}", { n: ents.total })}</p>
      {/if}
    </article>
  {/if}
{:else if tab === "collector"}
  {#if col === null}
    <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
  {:else if !col.enabled}
    <article class="card glass-2 rise"><h3>{t("Колектор вимкнено")}</h3>
      <p class="muted">{t("Він записує зміни станів у домі, щоб бачити звички: коли встають, де буває світло без людей.")}
        {col.installed === false ? t("Збирає події окрема програма behavior/collector.py у теці дому; у цьому домі її немає, а до складу Mozok вона поки не входить.") : t("Увімкнути: у config.yaml ядра engines → collector → enabled: true, далі перезапустити ядро.")}</p></article>
  {:else}
    <article class="card glass-2 rise head">
      <div class="row">
        <Dot state={col.paused ? "warn" : col.health === "ok" && tel.live !== false ? "ok" : col.health === "ok" ? "unknown" : "warn"} />
        <div class="it">
          <h3>{col.paused ? t("Колектор на паузі") : col.health === "ok" ? t("Колектор збирає події") : col.health === "reconnecting" ? t("Колектор під'єднується до Home Assistant") : col.health === "standby" ? t("Колектор чекає: стор зайнятий іншим процесом") : t("Колектор не працює")}</h3>
          <span class="muted selectable">{col.paused ? t("з {t}, поставив {by}", { t: stamp(col.paused.at), by: col.paused.by }) : col.last_error || (tel.disk_paused ? t("мало місця на диску: запис зупинено, відкинуто подій {n}", { n: num(tel.dropped) }) : tel.started ? t("окремий процес, працює з {t}", { t: stamp(Number(tel.started)) }) : t("підписка на зміни стану в Home Assistant"))}</span>
        </div>
        {#if canAct}
          {#if col.paused}<Button kind="accent" busy={busy === "pause"} onclick={() => setPause(false)}>{t("Зняти паузу")}</Button>
          {:else}<Button busy={busy === "pause"} onclick={pause}>{t("Пауза")}</Button>{/if}
          {#if tel.pid}<Button kind="ghost" busy={busy === "restart"} onclick={restartCollector}>{t("Перезапустити")}</Button>{/if}
        {/if}
      </div>
    </article>

    <article class="card glass-2 rise" style:--i={1}>
      <h3>{t("Потік від запуску колектора")}</h3>
      <div class="stats">
        <div><b class="num">{tel.in_per_sec ?? "—"}</b><span class="muted">{t("подій за секунду")}</span></div>
        <div><b class="num">{num(tel.events_in)}</b><span class="muted">{t("отримано")}</span></div>
        <div><b class="num">{num(tel.written)}</b><span class="muted">{t("записано")}</span></div>
        <div><b class="num">{num(tel.skip_scope)}</b><span class="muted">{t("відсіяно: поза скоупом збору")}</span></div>
        <div><b class="num">{num(tel.gaps)}</b><span class="muted">{t("розривів")}</span></div>
        <div><b class="num">{num(tel.backfilled)}</b><span class="muted">{t("дозаповнено з історії")}</span></div>
        <div><b class="num">{num(tel.frigate)}</b><span class="muted">{t("подій із камер")}</span></div>
        <div><b class="num">{num(tel.people)}</b><span class="muted">{t("подій про людей")}</span></div>
      </div>
      {#if Number(tel.events_in ?? 0) > 0}<div class="flow"><Stack parts={flow} format={num} label={t("Що стається з отриманими подіями")} /></div>{/if}
    </article>

    {#if skipRows.length}
      <article class="card glass-2 rise" style:--i={1}>
        <h3>{t("Чому події не записано")}</h3>
        <ul class="list">
          {#each skipRows as [k, n] (k)}
            <li class="cut">
              <span>{SKIPS[k]?.() ?? k}</span>
              <span class="track"><i style:width={`${(n / skipMax) * 100}%`}></i></span>
              <span class="num muted">{num(n)}</span>
            </li>
          {/each}
        </ul>
        <p class="muted foot">{t("Лічильники від запуску колектора. Відсіяне за порогом і повтори — на діаграмі вище.")}</p>
      </article>
    {/if}

    <article class="card glass-2 rise" style:--i={2}>
      <h3>{t("Записано за годину, остання доба")}</h3>
      <Bars bars={col.hourly.map((x) => ({ key: x.t, value: x.n, tip: `${hh(x.t)} · ${num(x.n)}` }))} label={t("Записано за годину, остання доба")}
            left={col.hourly.length ? hh(col.hourly[0].t) : ""} right={col.hourly.length ? hh(col.hourly[col.hourly.length - 1].t) : ""}
            caption={t("найбільше за годину: {n}", { n: num(hourMax) })} height={120} />
    </article>

    <article class="card glass-2 rise" style:--i={3}>
      <h3>{t("Що й скільки збирається")}</h3>
      {#if sets && draft}
        <div class="set">
          <div class="lbl"><span>{t("Ролі з моделі будинку")}</span><span class="muted">{t("події сутностей із цими ролями записуються")}</span></div>
          <div class="chips">
            {#each sets.roles_known as r (r)}
              <button class={["chip", { on: draft.roles.includes(r) }]} aria-pressed={draft.roles.includes(r)} disabled={!canAct} onclick={() => (draft!.roles = flip(draft!.roles, r))}>{roleName(r)}</button>
            {/each}
          </div>
          <div class="lbl"><span>{t("Додаткові типи сутностей")}</span><span class="muted">{t("кожна зміна стану сутностей цих типів, навіть поза моделлю")}</span></div>
          <div class="chips">
            {#each domains as x (x)}
              <button class={["chip", "mono", { on: draft.extra_domains.includes(x) }]} aria-pressed={draft.extra_domains.includes(x)} disabled={!canAct} onclick={() => (draft!.extra_domains = flip(draft!.extra_domains, x))}>{x}</button>
            {/each}
            {#if canAct}
              <input class="add" bind:value={newDomain} placeholder={t("додати тип")} spellcheck="false" onkeydown={(e) => e.key === "Enter" && addDomain()} />
            {/if}
          </div>
          <div class="lbl"><span>{t("Пороги запису")}</span><span class="muted">{t("зміна, менша за поріг, не записується")}</span></div>
          <div class="nums">
            {#each Object.keys(draft.bands) as k (k)}
              <label><span class="muted">{BANDS[k]?.() ?? k}</span>
                <input type="number" step="0.1" min={sets.limits.bands[k]?.[0]} max={sets.limits.bands[k]?.[1]} disabled={!canAct} bind:value={draft.bands[k]} /></label>
            {/each}
          </div>
          <div class="lbl"><span>{t("Термін зберігання")}</span><span class="muted">{t("старші файли колектор прибирає сам; скорочення потребує підтвердження")}</span></div>
          <div class="nums">
            <label><span class="muted">{t("днів")}</span>
              <input type="number" step="1" min={sets.limits.retention_days[0]} max={sets.limits.retention_days[1]} disabled={!canAct} bind:value={draft.retention_days} /></label>
          </div>
        </div>
        <ul class="facts">
          <li><div class="it"><span>{t("Енергетичних датчиків")}</span><span class="muted num">{col.settings.energy}</span></div></li>
          <li><div class="it"><span>{t("Дозаповнення після розриву")}</span><span class="muted num">{col.settings.backfill_max_sec != null ? t("до {n} год", { n: Math.round(col.settings.backfill_max_sec / 3600) }) : "—"}</span></div></li>
        </ul>
        {#if canAct}
          <div class="row end">
            <span class="muted foot grow">{dirty ? t("Є незбережені зміни.") : sets.changed.length ? t("Змінено відносно типових: {n}.", { n: sets.changed.length }) : t("Типові налаштування колектора.")}</span>
            {#if sets.changed.length && !dirty}<Button kind="ghost" busy={busy === "settings"} onclick={() => saveSettings({ reset: true })}>{t("Повернути типові")}</Button>{/if}
            {#if dirty}<Button kind="ghost" onclick={() => (draft = copy(sets!.current))}>{t("Скасувати зміни")}</Button>{/if}
            <Button kind="accent" busy={busy === "settings"} disabled={!dirty} onclick={() => saveSettings()}>{t("Зберегти")}</Button>
          </div>
        {/if}
      {:else}
        <ul>
          <li><div class="it"><span>{t("Ролі з моделі будинку")}</span><span class="muted">{col.settings.roles.map(roleName).join(", ") || "—"}</span></div></li>
          <li><div class="it"><span>{t("Додаткові типи сутностей")}</span><span class="muted selectable">{col.settings.extra_domains.join(", ") || "—"}</span></div></li>
          <li><div class="it"><span>{t("Термін зберігання")}</span><span class="muted num">{col.settings.retention_days != null ? t("{n} днів", { n: col.settings.retention_days }) : "—"}</span></div></li>
        </ul>
      {/if}
    </article>
  {/if}
{:else if store === null}
  <p class="muted empty">{core.online ? t("Завантажую…") : t("Ядро не відповідає")}</p>
{:else}
  <article class="card glass-2 rise head">
    <div class="row">
      <Dot state={store.files ? (store.free_bytes != null && store.free_floor_bytes != null && store.free_bytes < store.free_floor_bytes ? "warn" : "ok") : "unknown"} />
      <div class="it">
        <h3>{store.files ? t("База: {s}, днів: {n}", { s: size(store.bytes), n: store.days_count }) : t("База порожня")}</h3>
        {#if !store.files}<span class="muted">{t("Сюди колектор складає зміни станів, по файлу на день. Перші дані з'являться за кілька хвилин після його запуску.")}</span>{/if}
        <span class="muted selectable">{store.dir}</span>
      </div>
    </div>
  </article>

  <article class="card glass-2 rise" style:--i={1}>
    <h3>{t("Розмір і місце")}</h3>
    <div class="stats">
      <div><b class="num">{store.oldest ?? "—"}</b><span class="muted">{t("найстаріший запис")}</span></div>
      <div><b class="num">{size(store.avg_day_bytes)}</b><span class="muted">{t("на день, середнє за тиждень")}</span></div>
      <div><b class="num">{size(store.year_bytes)}</b><span class="muted">{t("прогноз на рік")}</span></div>
      <div><b class="num">{size(store.today_bytes)}</b><span class="muted">{t("сьогодні, ще не стиснено")}</span></div>
      <div><b class="num">{size(store.free_bytes)}</b><span class="muted">{t("вільно на диску")}</span></div>
      <div><b class="num">{size(store.cap_bytes)}</b><span class="muted">{t("стеля розміру бази")}</span></div>
      <div><b class="num">{store.retention_days != null ? t("{n} днів", { n: store.retention_days }) : "—"}</b><span class="muted">{t("термін зберігання")}</span></div>
      <div><b class="num">{size(store.free_floor_bytes)}</b><span class="muted">{t("поріг вільного місця: нижче — запис на паузі")}</span></div>
    </div>
    <div class="flow">
      <div class="row end"><Seg bind:value={grow} label={t("Період")} options={[["30", t("30 днів")], ["90", t("90 днів")]]} /></div>
      <Bars bars={growDays.map((x) => ({ key: x.day, value: x.bytes, tip: `${x.day} · ${size(x.bytes)}` }))} label={t("Розмір за день")}
            left={growDays[0]?.day ?? ""} right={growDays[growDays.length - 1]?.day ?? ""}
            caption={t("розмір за день, стиснено; разом за період {s}", { s: size(growDays.reduce((a, x) => a + x.bytes, 0)) })} />
    </div>
    <p class="muted foot">{t("Коли місця на диску мало, колектор лише зупиняє запис; історію він сам не стирає.")}</p>
  </article>

  <article class="card glass-2 rise" style:--i={2}>
    <div class="row">
      <Dot state={!store.verified ? "unknown" : store.verified.ok && !store.verified.missing_days.length ? "ok" : store.verified.ok ? "warn" : "crit"} />
      <div class="it"><h3>{t("Цілість файлів")}</h3>
        <span class="muted num">{store.verified
          ? t("перевірено {t}: файлів {f}, записів {r}", { t: stamp(store.verified.at), f: num(store.verified.files), r: num(store.verified.records) })
          : t("ще не перевіряли; кожен файл читається до кінця, нічого не змінюється")}</span></div>
      {#if canAct}<Button busy={busy === "verify"} disabled={!!busy || store.verifying} onclick={verify}>{t("Перевірити")}</Button>{/if}
    </div>
    {#if store.verified && (store.verified.bad.length || store.verified.missing_days.length)}
      <ul class="list">
        {#each store.verified.bad as x (x.file)}
          <li class="ent"><span class="selectable">{x.file}</span>
            <span class="muted selectable">{x.error === "empty" ? t("файл порожній") : x.error === "json" ? t("останній запис обірвано") : t("файл не читається до кінця")}{x.detail ? " · " + x.detail : ""}</span></li>
        {/each}
        {#if store.verified.missing_days.length}
          <li class="ent"><span>{t("Дні без файла: {n}", { n: store.verified.missing_days.length })}</span>
            <span class="muted selectable">{store.verified.missing_days.slice(0, 40).join(", ")}{store.verified.missing_days.length > 40 ? " …" : ""}</span></li>
        {/if}
      </ul>
    {/if}
  </article>

  {#if heat}
    <article class="card glass-2 rise pad" style:--i={2}>
      <h3>{t("Коли дім найактивніший")}</h3>
      <Heat rows={heat.days.map(dayName)} cols={Array.from({ length: 24 }, (_, h) => String(h).padStart(2, "0"))} values={heat.values} label={t("Записів за годину, останній тиждень")}
            caption={t("записів за годину, останній тиждень; насиченіше — більше")}
            tip={(r, c, v) => `${dayName(heat!.days[r])}, ${String(c).padStart(2, "0")}:00 · ${v == null ? t("ще не настала") : num(v)}`} />
    </article>
  {/if}

  <article class="card glass-2 rise" style:--i={2}>
    <h3>{t("Зрізи")}</h3>
    <div class="filters">
      <Seg bind:value={dim} label={t("Зріз")} options={[["role", t("Роль")], ["zone", t("Зона")], ["entity", t("Сутність")], ["hour", t("Година")], ["domain", t("Тип")]]} />
      <Seg bind:value={hours} label={t("Період")} options={[["24", t("доба")], ["168", t("тиждень")], ["720", t("місяць")]]} />
      <select bind:value={cutZone} aria-label={t("Зона")}>
        <option value="">{t("усі зони")}</option>
        {#each areas as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
      </select>
      <select bind:value={cutRole} aria-label={t("Роль")}>
        <option value="">{t("усі ролі")}</option>
        {#each Object.keys(model?.totals.roles ?? {}) as r (r)}<option value={r}>{roleName(r)}</option>{/each}
      </select>
    </div>
    {#if cut}
      <ul class={["list", { dim: cutBusy }]}>
        {#each cut.top as x (x.key)}
          <li class="cut">
            <span class="selectable">{keyName(x.key)}</span>
            <span class="track"><i style:width={`${(x.count / cutMax) * 100}%`}></i></span>
            <span class="num muted">{num(x.count)}</span>
          </li>
        {/each}
      </ul>
      <p class="muted foot">{t("Усього записів за період: {n}", { n: num(cut.total) })}</p>
      {#if !remote()}
        <div class="row end">
          <span class="muted foot grow selectable">{exported ? t("Збережено: {f} · {s}", { f: exported.file, s: size(exported.bytes) }) : t("Записи за цей період і фільтр можна зберегти файлом у {d}. База не змінюється.", { d: store.export_dir ?? "" })}</span>
          <Button busy={busy === "export-csv"} disabled={!!busy || !cut.total} onclick={() => doExport("csv")}>{t("Експорт у CSV")}</Button>
          <Button busy={busy === "export-parquet"} disabled={!!busy || !cut.total} onclick={() => doExport("parquet")}>{t("Експорт у Parquet")}</Button>
        </div>
      {/if}
    {:else}
      <p class="muted">{t("Завантажую…")}</p>
    {/if}
  </article>

  <article class="card glass-2 rise" style:--i={3}>
    <div class="row">
      <div class="it"><h3>{t("Патерни: що зазвичай іде одне за одним")}</h3>
        <span class="muted">{pats ? t("за тиждень, пораховано {t}", { t: stamp(pats.at) }) : t("за тиждень; рахунок триває кілька секунд")}</span></div>
      <Seg bind:value={withAuto} label={t("Автоматизації")} options={[[false, t("без автоматизованого")], [true, t("усе")]]} onchange={(v) => { withAuto = v; if (pats) loadPatterns(); }} />
      <Button busy={busy === "patterns"} onclick={() => loadPatterns(!!pats)}>{pats ? t("Перерахувати") : t("Порахувати")}</Button>
    </div>
    {#if pats}
      <ul class="list">
        {#each pats.candidates as p (p.a.eid + p.a.state + p.b.eid + p.b.state)}
          <li class="ent">
            <span class="selectable">{p.a.name || p.a.eid} <span class="muted">{p.a.state}</span> → {p.b.name || p.b.eid} <span class="muted">{p.b.state}</span></span>
            <span class="muted num">{[zoneName(p.a.zone) === zoneName(p.b.zone) ? zoneName(p.a.zone) : `${zoneName(p.a.zone)} → ${zoneName(p.b.zone)}`,
              t("разів: {n}", { n: p.support }), t("у {n} % випадків", { n: Math.round(p.p_b_given_a * 100) }), t("через {t}", { t: lag(p.median_lag_s) }),
              p.already_automated ? t("уже автоматизовано") : ""].filter(Boolean).join(" · ")}</span>
          </li>
        {/each}
      </ul>
      {#if !pats.candidates.length}<p class="muted">{t("Стійких послідовностей за цей період не знайдено.")}</p>{/if}
    {/if}
  </article>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => { const go = ask!.run; ask = null; go(); }} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); }
  h3 { margin: 0 0 var(--s2); font-size: var(--f-m); font-weight: 600; }
  .head h3, .row h3 { margin: 0; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: var(--s2) 0; }
  li + li { box-shadow: inset 0 1px 0 var(--line); }
  .row { display: flex; align-items: center; gap: var(--s3); min-height: 32px; flex-wrap: wrap; }
  .it { flex: 1; display: grid; min-width: 200px; gap: 1px; }
  .it .muted, .ent .muted, .foot { font-size: var(--f-xs); overflow-wrap: anywhere; }
  .ent { display: grid; gap: 1px; }
  .sub { margin-top: var(--s2); padding-left: var(--s4); max-height: 340px; overflow-y: auto; }
  .list { max-height: 460px; overflow-y: auto; margin-top: var(--s2); }
  .list.dim { opacity: 0.5; }
  .foot { margin: var(--s2) 0 0; }
  .empty { padding: var(--s5); }
  .floor { font-size: var(--f-xs); margin: var(--s3) 0 var(--s1); }
  .chips { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .chip {
    display: inline-flex; align-items: center; gap: var(--s2); min-height: 28px; padding: 2px var(--s3); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s);
  }
  .chip .num { color: var(--muted); font-size: var(--f-xs); }
  .chip.risky { box-shadow: inset 0 0 0 1px var(--warn, var(--crit)); }
  .chip.on { background: var(--accent); color: #fff; box-shadow: none; }
  .chip.on .num { color: #fff; }
  .filters { display: flex; flex-wrap: wrap; gap: var(--s2); align-items: center; }
  .filters input { flex: 2 1 200px; }
  .filters select { flex: 1 1 140px; }
  select, input {
    min-width: 0; min-height: 30px; padding: var(--s1) var(--s3); border: 0; border-radius: var(--r-s);
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit; font-size: var(--f-s);
  }
  input { user-select: text; -webkit-user-select: text; }
  select:focus, input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  option { background: rgb(var(--base)); color: var(--text); }
  .stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: var(--s3) var(--s4); }
  .stats div { display: grid; gap: 1px; }
  .stats b { font-size: 18px; font-weight: 600; }
  .stats .muted { font-size: var(--f-xs); }
  .card.pad { padding-bottom: var(--s4); }
  .flow { margin-top: var(--s4); }
  .cut { display: grid; grid-template-columns: minmax(120px, 1.2fr) 2fr auto; gap: var(--s3); align-items: center; font-size: var(--f-s); }
  .cut > :first-child { overflow-wrap: anywhere; }
  .track { height: 8px; border-radius: 999px; background: var(--hover); overflow: hidden; }
  .track i { display: block; height: 100%; border-radius: 999px; background: var(--accent); }
  /* AH-172 */
  .tree { margin-top: var(--s4); padding-top: var(--s3); box-shadow: inset 0 1px 0 var(--line); }
  .devs { max-height: 520px; overflow-y: auto; }
  .devs > li { padding: 0; }
  .dev {
    display: flex; align-items: center; gap: var(--s3); width: 100%; min-height: 36px; padding: var(--s2) var(--s2); border: 0; border-radius: var(--r-s);
    background: none; color: var(--text); font: inherit; font-size: var(--f-s); text-align: left;
  }
  .dev:not(:disabled):hover { background: var(--hover); }
  .dev .muted { margin-left: auto; font-size: var(--f-xs); text-align: right; }
  .leaf { display: flex; align-items: center; gap: var(--s3); }
  .set { display: grid; gap: var(--s2); }
  .lbl { display: grid; gap: 1px; margin-top: var(--s3); }
  .lbl:first-child { margin-top: 0; }
  .lbl .muted, .nums .muted { font-size: var(--f-xs); }
  .chip:disabled { opacity: 0.6; }
  .chip.mono { font-size: var(--f-xs); }
  .add { width: 130px; min-height: 28px; border-radius: 999px; font-size: var(--f-xs); }
  .nums { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: var(--s3); }
  .nums label { display: grid; gap: var(--s1); }
  .nums input { width: 100%; }
  .facts { margin-top: var(--s3); box-shadow: inset 0 1px 0 var(--line); }
  .row.end { justify-content: flex-end; margin-top: var(--s3); }
  .grow { flex: 1; min-width: 200px; margin: 0; }
</style>
