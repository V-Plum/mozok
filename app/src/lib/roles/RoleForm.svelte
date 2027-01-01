<script lang="ts">
  // Форма власної ролі: розділи Mozok, можливості самого агента, чи питати про кожну зміну, вказівки.
  import { t } from "$lib/i18n.svelte";
  import type { OwnRole, RolesInfo } from "./types";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { info, form = $bindable(), busy, onsave, oncancel }: { info: RolesInfo; form: OwnRole; busy: boolean; onsave: () => void; oncancel: () => void } = $props();

  const LEVELS = $derived([["", t("немає")], ["read", t("читати")], ["act", t("читати й міняти")]] as const);
  const empty = $derived(!Object.values(form.areas).some(Boolean) && !form.cli.length);

  function toggle(id: string, on: boolean) {
    let next = on ? [...form.cli, id] : form.cli.filter((c) => c !== id);
    if (id === "edit" && on) next = [...new Set([...next, "files"])]; // правити, не читаючи, агент не вміє
    if (id === "files" && !on) next = next.filter((c) => c !== "edit");
    form.cli = next;
  }
</script>

<form onsubmit={(e) => { e.preventDefault(); if (!busy && !empty && form.title.trim()) onsave(); }}>
  <h3>{form.id ? t("Роль «{r}»", { r: form.title }) : t("Нова роль")}</h3>
  <label><span class="muted">{t("Назва")}</span><input bind:value={form.title} maxlength={info.limits.title} required spellcheck="false" /></label>
  <label><span class="muted">{t("Пояснення для себе")}</span><input bind:value={form.note} maxlength={info.limits.note} placeholder={t("необов'язково")} /></label>

  <fieldset>
    <legend>{t("Що роль має в Mozok")}</legend>
    {#each info.areas as a (a.id)}
      <div class="line">
        <div class="grow"><span>{a.title}</span><p class="muted">{a.note}</p></div>
        <Seg value={form.areas[a.id] ?? ""} options={LEVELS} label={a.title} onchange={(v) => (form.areas = { ...form.areas, [a.id]: v })} />
      </div>
    {/each}
  </fieldset>

  <fieldset>
    <legend>{t("Що агент має крім Mozok")}</legend>
    {#each info.cli as c (c.id)}
      <label class="check">
        <input type="checkbox" checked={form.cli.includes(c.id)} onchange={(e) => toggle(c.id, e.currentTarget.checked)} />
        <span>{c.title}<small class="muted">{c.note}</small></span>
      </label>
    {/each}
  </fieldset>

  <label class="check">
    <input type="checkbox" bind:checked={form.ask} />
    <span>{t("Питати про кожну зміну")}<small class="muted">{t("Дозволи «завжди» й «на час» на таку роль не діють.")}</small></span>
  </label>

  <label><span class="muted">{t("Вказівки агентові")}</span>
    <textarea bind:value={form.text} rows="5" maxlength={info.limits.text} placeholder={t("Чим ця роль займається, на що зважати, як відповідати. Права вказівки не змінюють.")}></textarea></label>

  <p class="muted">{form.id ? t("Зміна діє з наступного запуску агента: вільні розмови з цією роллю зупиняться й продовжать із новою з наступного повідомлення. Якщо змінити можливості, дозволи «завжди» й «на час» у її розмовах і дорученнях треба буде дати заново.")
    : t("Роль з'явиться у виборі ролі для нових розмов і доручень.")}</p>
  {#if empty}<p class="muted" role="status">{t("Виберіть хоч одну можливість.")}</p>{/if}
  <div class="row"><Button kind="accent" {busy} disabled={empty || !form.title.trim()}>{t("Зберегти")}</Button><Button kind="ghost" onclick={oncancel}>{t("Скасувати")}</Button></div>
</form>

<style>
  form { display: grid; gap: var(--s3); max-width: 680px; }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  label { display: grid; gap: 4px; font-size: var(--f-xs); }
  input:not([type="checkbox"]), textarea { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; font-size: var(--f-s); box-shadow: inset 0 0 0 1px var(--line); }
  textarea { resize: vertical; }
  input:focus-visible, textarea:focus-visible { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  fieldset { border: 0; margin: 0; padding: 0; display: grid; gap: var(--s2); min-width: 0; }
  legend { padding: 0 0 var(--s1); font-weight: 600; font-size: var(--f-s); }
  .line { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .line p { margin: 0; font-size: var(--f-xs); }
  .grow { flex: 1; min-width: 200px; }
  .check { display: flex; align-items: flex-start; gap: var(--s2); font-size: var(--f-s); }
  .check small { display: block; font-size: var(--f-xs); }
  form > p { margin: 0; font-size: var(--f-xs); }
  .row { display: flex; gap: var(--s2); }
</style>
