<script lang="ts">
  // Вкладка «Модель» сторінки «Дані»: склад моделі будинку, розбіжності з Home Assistant, зони й сутності.
  import { slide } from "svelte/transition";
  import { core, isWeb, why } from "$lib/core.svelte";
  import { dataEntities, dataModelCheck, dataModelRegenerate, dataZone } from "$lib/data";
  import { num, roleName, stamp } from "$lib/dataNames";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef, ModelDiffItem, ModelEntity, ModelInfo, ModelZone, ZoneEntity } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import Dot from "$lib/ui/Dot.svelte";
  import Ring from "$lib/ui/charts/Ring.svelte";
  import Stack from "$lib/ui/charts/Stack.svelte";

  // Модель і ознаку «зайнято» тримає сторінка: вони спільні для вкладок.
  let { active, model = $bindable(), busy = $bindable(), load, toast }: {
    active: boolean; model: ModelInfo | null; busy: string; load: () => void; toast: (ok: boolean, text: string) => void;
  } = $props();
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);
  let ents = $state<{ total: number; items: ModelEntity[] } | null>(null);
  let q = $state("");
  let zone = $state("");
  let role = $state("");
  let open = $state(""); // розгорнута група розбіжностей
  let zinfo = $state<ModelZone | null>(null); // розгорнута зона: пристрої й сутності
  let devOpen = $state("");
  const canAct = $derived(!isWeb || core.web.can_act);
  const areas = $derived((model?.floors ?? []).flatMap((f) => f.areas));
  const VIZ = ["var(--viz-1)", "var(--viz-2)", "var(--viz-3)"];
  const roleParts = $derived.by(() => {
    const all = Object.entries(model?.totals.roles ?? {}).sort((a, b) => b[1] - a[1]);
    const top = all.slice(0, 3).map(([r, n], i) => ({ key: r, label: roleName(r), value: n, color: VIZ[i] }));
    const rest = all.slice(3).reduce((a, [, n]) => a + n, 0);
    return rest ? [...top, { key: "_rest", label: t("решта ролей: {n}", { n: all.length - 3 }), value: rest, color: "var(--unknown)" }] : top;
  });
  const pres = $derived(model?.presence ?? null);
  const presAll = $derived(pres ? pres.ok + pres.unavailable + pres.missing : 0);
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
  async function loadEnts() {
    try {
      ents = await dataEntities(q, zone, role);
    } catch {}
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

  let timer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    void q; void zone; void role; // пошук із невеликою затримкою
    clearTimeout(timer);
    timer = setTimeout(loadEnts, 250);
  });
  $effect(() => {
    void prefs.lang;
    if (core.online && active) loadZone(zone);
  });
  $effect(() => {
    void prefs.lang;
    if (core.online && active) load();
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


{#if active}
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
  .card.pad { padding-bottom: var(--s4); }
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
  .chip:disabled { opacity: 0.6; }
</style>
