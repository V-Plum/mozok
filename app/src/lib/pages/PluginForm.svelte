<script lang="ts">
  // Налаштування одного плагіна (AH-189): поля описує його plugin.yaml, перевіряє й зберігає ядро.
  import { t } from "$lib/i18n.svelte";
  import { words, type PluginField, type PluginRow, type SettingValue } from "$lib/plugins";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { plugin, busy, disabled, onsave }: {
    plugin: PluginRow; busy: boolean; disabled: boolean; onsave: (v: Record<string, SettingValue>) => void;
  } = $props();

  const fields = $derived(plugin.settings ?? []);
  let edits = $state<Record<string, SettingValue>>({}); // лише змінене людиною: решта — як у ядрі
  const now = (f: PluginField) => (f.key in edits ? edits[f.key] : f.value);
  const changed = $derived(fields.filter((f) => now(f) !== f.value || plugin.unfit?.includes(f.key)));
  const gap = $derived(fields.some((f) => (f.type === "number" && now(f) === null) || (f.required && (now(f) === "" || now(f) === null))));
  const w = (s: string) => words(plugin, s);

  const save = () => onsave(Object.fromEntries(changed.map((f) => [f.key, now(f)])));
  const idOf = (f: PluginField) => `plugin-${plugin.id}-${f.key}`;
</script>

<div class="set">
  {#if plugin.unfit?.length}<p class="error">{t("Збережене значення не підходить, тож діє типове: {list}", { list: fields.filter((f) => plugin.unfit!.includes(f.key)).map((f) => w(f.title)).join(", ") })}</p>{/if}
  <!-- Числове поле не отримує назад те, що щойно ввели: недописане «-» чи «4.» браузер віддає як порожнє, і запис стер би його. -->
  {#each fields as f (f.key)}
    <div class="field">
      <label for={f.type === "flag" ? undefined : idOf(f)}>{w(f.title)}</label>
      {#if f.type === "flag"}
        <Seg value={now(f) === true} label={w(f.title)} options={[[true, t("Так")], [false, t("Ні")]]} {disabled} onchange={(v: boolean) => (edits[f.key] = v)} />
      {:else if f.type === "choice"}
        <select id={idOf(f)} value={now(f)} {disabled} onchange={(e) => (edits[f.key] = e.currentTarget.value)}>
          {#each f.options as o (o.value)}<option value={o.value}>{w(o.title)}</option>{/each}
        </select>
      {:else if f.type === "number"}
        <span class="num unit"><input id={idOf(f)} type="number" step={f.whole ? 1 : "any"} min={f.min} max={f.max} value={f.value} {disabled} aria-describedby={f.hint ? idOf(f) + "-hint" : undefined}
          oninput={(e) => (edits[f.key] = Number.isNaN(e.currentTarget.valueAsNumber) ? null : e.currentTarget.valueAsNumber)} />{w(f.unit)}</span>
      {:else}
        <input id={idOf(f)} class="text" type="text" maxlength="500" autocomplete="off" spellcheck="false" value={now(f)} {disabled} required={f.required} aria-describedby={f.hint ? idOf(f) + "-hint" : undefined}
          oninput={(e) => (edits[f.key] = e.currentTarget.value)} />
      {/if}
    </div>
    {#if f.hint}<p class="muted hint" id={idOf(f) + "-hint"}>{w(f.hint)}</p>{/if}
  {/each}
  <div class="row"><Button kind="accent" {busy} disabled={disabled || gap || !changed.length} onclick={save}>{t("Зберегти")}</Button></div>
</div>

<style>
  .set { display: grid; gap: var(--s2); padding: var(--s3); border-radius: var(--r-s); background: var(--hover); }
  .field, .row { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); min-height: 32px; flex-wrap: wrap; }
  .row { justify-content: flex-end; }
  .error { color: var(--warn); }
  .hint { font-size: var(--f-s); }
  .unit { display: inline-flex; align-items: center; gap: var(--s2); }
  input, select { min-height: 34px; padding: 0 var(--s3); border: 1px solid var(--line); border-radius: var(--r-s); background: rgb(var(--surface) / 0.6); color: var(--text); font: inherit; }
  input[type="number"] { width: 110px; }
  .text { flex: 0 1 300px; min-width: 0; }
  @media (max-width: 760px) { .text { flex: 1 1 100%; } }
</style>
