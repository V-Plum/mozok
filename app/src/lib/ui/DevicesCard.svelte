<script lang="ts">
  // Здоров'я пристроїв (AH-208): які батарейки міняти й купити, хто замовк, які ланки Zigbee ослабли.
  import { core, deviceHealth, deviceSet, isWeb, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { BatteryRow, DeviceHealthInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dot from "$lib/ui/Dot.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  let info = $state<DeviceHealthInfo | null>(null);
  let all = $state(false); // показати й ті, з якими все гаразд
  let busy = $state("");
  const canAct = $derived(!isWeb || !!core.web.can_act);
  const due = $derived((info?.batteries ?? []).filter((b) => b.state === "now" || b.state === "soon"));
  const rest = $derived((info?.batteries ?? []).filter((b) => b.state === "later" || b.state === "ok"));
  const lists = $derived([
    { title: t("Замінити цього місяця"), rows: due.filter((b) => !b.charge) },
    { title: t("Зарядити цього місяця"), rows: due.filter((b) => b.charge) },
  ].filter((x) => x.rows.length));
  const calm = $derived(!!info && !due.length && !info.silent.length && !info.links.length);

  let turn = 0; // відповідь на старіше запитання не має стерти щойно збережене
  async function load() {
    const mine = turn;
    try {
      const got = await deviceHealth();
      if (mine === turn && !busy) info = got;
    } catch {
      /* ядро старішої версії або не відповідає: картки просто немає */
    }
  }
  async function set(id: string, what: { type?: string; muted?: boolean; charge?: boolean }) {
    busy = id;
    const mine = ++turn; // правка типу й позначка можуть піти разом: діє відповідь на останню
    try {
      const got = await deviceSet(id, what);
      if (mine === turn) info = got;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return false;
    } finally {
      if (mine === turn) busy = "";
    }
    return true;
  }
  // Поле показує збережене: не записалось — повертаємо попереднє.
  async function retype(el: HTMLInputElement, b: BatteryRow) {
    if (!(await set(b.id, { type: el.value.trim() }))) el.value = b.type;
  }
  // Вбудований акумулятор (AH-327): його заряджають, тож тип батарейки не потрібен.
  async function recharge(el: HTMLInputElement, b: BatteryRow) {
    if (!(await set(b.id, { charge: el.checked }))) el.checked = !!b.charge;
  }
  async function hush(d: { id: string; name: string }) {
    if (await set(d.id, { muted: true })) toast(true, t("Про «{name}» нагадувань не буде: ні про батарейку, ні про мовчання. Повернути можна внизу картки.", { name: d.name }));
  }
  const day = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { day: "numeric", month: "long" });
  const left = (d: number) => (d < 14 ? t("вистачить приблизно на {n} дн.", { n: d }) : d < 60 ? t("вистачить приблизно на {n} тиж.", { n: Math.round(d / 7) }) : t("вистачить приблизно на {n} міс.", { n: Math.round(d / 30) }));
  const quiet = (since: number) => { const h = Math.max(1, Math.round((Date.now() / 1000 - since) / 3600)); return h < 48 ? t("мовчить {n} год", { n: h }) : t("мовчить {n} дн.", { n: Math.round(h / 24) }); };
  function about(b: BatteryRow): string {
    return [b.area, b.level == null ? t("рівень невідомий") : `${b.level} %`, b.state === "now" ? (b.charge ? t("зарядіть зараз") : t("замініть зараз")) : b.days != null ? left(b.days) : b.state === "soon" ? t("рівень низький") : "",
            b.replaced ? (b.charge ? t("заряджено {d}", { d: day(b.replaced) }) : t("замінено {d}", { d: day(b.replaced) })) : ""].filter(Boolean).join(" · ");
  }
  // «Огляд» відкривається раніше, ніж з'являється зв'язок з ядром; і перший огляд пристроїв ядро робить не одразу.
  const known = $derived(!!info?.at);
  $effect(() => {
    if (!core.online) return;
    load();
    const id = setInterval(load, known ? 120000 : 10000);
    return () => clearInterval(id);
  });
</script>

{#snippet mute(d: { id: string; name: string })}
  <Button kind="ghost" label={t("Не стежити: {name}", { name: d.name })} onclick={() => hush(d)}>{t("Не стежити")}</Button>
{/snippet}
{#snippet battery(b: BatteryRow)}
  <li><div class="row"><Dot state={b.state === "now" ? "warn" : b.state === "soon" ? "unknown" : "ok"} size="s" />
      <div class="it"><span class="selectable">{b.name}</span><span class="muted num selectable">{about(b)}</span></div>
      {#if canAct}
        {#if b.charge !== undefined}
          <label class="charge"><input type="checkbox" checked={b.charge} aria-label={t("Потрібно зарядити: {name}", { name: b.name })} onchange={(e) => recharge(e.currentTarget, b)} />
            <span>{t("Потрібно зарядити")}</span></label>
        {/if}
        {#if !b.charge}
          <input class="kind" value={b.type} maxlength="20" placeholder={t("тип, напр. 2×AAA")} aria-label={t("Тип батарейок: {name}", { name: b.name })} readonly={busy === b.id}
                 onchange={(e) => retype(e.currentTarget, b)} />
        {/if}
        {@render mute(b)}
      {:else if b.type && !b.charge}<span class="muted num">{b.type}</span>{/if}
    </div></li>
{/snippet}

{#if info?.at && (info.batteries.length || info.silent.length || info.links.length || info.muted.length)}
  <article class="card glass-2 rise">
    <h3>{t("Батарейки й пристрої")}</h3>
    {#if calm}<p class="muted">{info.gaps.length ? t("Батарейки міняти не треба.") : t("Датчики на зв'язку, батарейки міняти не треба.")}</p>{/if}
    {#if info.buy.length}
      <p class="buy selectable"><b>{t("Що купити:")}</b> {info.buy.map((x) => (x.type ? `${x.type} × ${x.n}` : t("тип не вказано: {names}", { names: x.names.join(", ") }))).join(" · ")}</p>
    {/if}
    {#each lists as l (l.title)}
      <h4>{l.title}</h4>
      <ul>{#each l.rows as b (b.id)}{@render battery(b)}{/each}</ul>
    {/each}
    {#if info.silent.length}
      <h4>{t("Давно мовчать")}</h4>
      <ul>
        {#each info.silent as s (s.id)}
          <li><div class="row"><Dot state="warn" size="s" />
              <div class="it"><span class="selectable">{s.name}</span>
                <span class="muted num selectable">{[s.area, quiet(s.since), s.flat ? (s.charge ? t("ймовірно, розрядився: зарядіть") : t("ймовірно, сіла батарейка")) : s.charge ? t("перевірте заряд і чи пристрій на місці") : s.battery ? t("перевірте батарейку й чи пристрій на місці") : t("перевірте живлення")].filter(Boolean).join(" · ")}</span></div>
              {#if canAct}{@render mute(s)}{/if}
            </div></li>
        {/each}
      </ul>
    {/if}
    {#if info.links.length}
      <h4>{t("Слабкий зв'язок Zigbee")}</h4>
      <ul>
        {#each info.links as l (l.id)}
          <li><div class="row"><Dot state="unknown" size="s" />
              <div class="it"><span class="selectable">{l.name}</span>
                <span class="muted num selectable">{[l.area, l.before != null ? t("якість {a} з 255, раніше {b}", { a: l.lqi, b: l.before }) : t("якість {a} з 255", { a: l.lqi })].filter(Boolean).join(" · ")}</span></div>
            </div></li>
        {/each}
      </ul>
      <p class="muted note">{t("Допомагає розетка чи лампа Zigbee на півдорозі до координатора: вони передають сигнал далі.")}</p>
    {/if}
    {#each info.gaps as g}<p class="muted note selectable">{g.title}</p>{/each}
    {#if rest.length || info.muted.length}
      <button class="more" aria-expanded={all} onclick={() => (all = !all)}>{all ? t("Сховати решту") : t("Решта батарейок: {n}", { n: rest.length })}{!all && info.muted.length ? " · " + t("без нагадувань: {n}", { n: info.muted.length }) : ""}</button>
      {#if all}
        <ul>
          {#each rest as b (b.id)}{@render battery(b)}{/each}
          {#each info.muted as m (m.id)}
            <li><div class="row"><Dot state="unknown" size="s" /><div class="it"><span class="selectable">{m.name}</span><span class="muted">{t("без нагадувань")}</span></div>
                {#if canAct}<Button kind="ghost" busy={busy === m.id} label={t("Стежити знову: {name}", { name: m.name })} onclick={() => set(m.id, { muted: false })}>{t("Стежити знову")}</Button>{/if}</div></li>
          {/each}
        </ul>
        <p class="muted note">{t("Дату видно лише там, де розряд помітний: багато батарейок тримають 100 % і сідають за кілька днів.")}</p>
      {/if}
    {/if}
  </article>
{/if}

<style>
  .card { container-type: inline-size; display: grid; gap: var(--s3); padding: var(--s5); border-radius: var(--r-l); }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  h4 { margin: var(--s2) 0 0; font-size: var(--f-s); font-weight: 600; color: var(--muted); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  .row { display: flex; align-items: center; gap: var(--s3); min-height: 36px; }
  .it { flex: 1; display: grid; min-width: 0; gap: 1px; }
  .it > * { overflow-wrap: anywhere; }
  .it > :not(:first-child) { font-size: var(--f-xs); }
  .charge { display: inline-flex; align-items: center; gap: var(--s2); min-height: 32px; font-size: var(--f-xs); color: var(--muted); cursor: pointer; }
  .charge input { flex: none; width: 18px; height: 18px; margin: 0; accent-color: var(--accent); }
  .kind { width: 15em; min-height: 32px; background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; font-size: var(--f-xs); box-shadow: inset 0 0 0 1px var(--line); }
  p { margin: 0; }
  .buy { overflow-wrap: anywhere; }
  .note { font-size: var(--f-xs); }
  .more { justify-self: start; min-height: 32px; padding: var(--s1) var(--s3); margin-left: calc(-1 * var(--s3)); border: 0; border-radius: 999px; background: none; color: var(--muted); font: inherit; font-size: var(--f-xs); }
  .more:hover { background: var(--hover); color: var(--text); }
  @container (max-width: 760px) { .row { flex-wrap: wrap; justify-content: flex-end; } .row .it { flex: 1 1 calc(100% - 40px); } .kind { flex: 1 1 15em; } }
</style>
