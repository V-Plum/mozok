<script lang="ts">
  // Форма нової розмови: тека, агент, роль, модель, режим дозволів.
  import { t } from "$lib/i18n.svelte";
  import type { ChatsInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import { cli, effortName, modeName, samePath, type ChatForm } from "./names";

  let { info, form = $bindable(), fresh, offer, modesOf, roleOf, oncreate, oncancel }: {
    info: ChatsInfo; form: ChatForm; fresh: string; oncreate: () => void; oncancel: () => void;
    offer: (provider: string | undefined, model: string) => { models: { id: string; title: string }[]; efforts: string[] };
    modesOf: (role?: string) => string[]; roleOf: (id?: string) => { title: string; note: string } | undefined;
  } = $props();
  const picked = $derived(info.roles?.find((r) => r.id === form.role));
</script>

<div class="newform">
  <h3>{t("Нова розмова")}</h3>
  <label><span class="muted">{t("Назва")}</span><input bind:value={form.title} placeholder={t("необов'язково")} spellcheck="false" /></label>
  <label><span class="muted">{t("Робоча тека")}</span><input bind:value={form.cwd} spellcheck="false" /></label>
  {#if form.cwd.trim() && !samePath(form.cwd, info.default_cwd)}
    <p class="hint">{t("Увага: правила й хуки, які посилаються на теку проєкту ({v}), працюють лише з робочою текою {dir}. В іншій теці вони можуть блокувати дії агента або не спрацювати.", { v: "$" + "{CLAUDE_PROJECT_DIR}", dir: info.default_cwd })}</p>
  {/if}
  {#if info.codex?.available}
    <label><span class="muted">{t("Агент")}</span>
      <select value={fresh} onchange={(e) => { form.provider = e.currentTarget.value; form.model = form.effort = form.role = ""; }}>
        {#if info.available}<option value="claude">Claude Code</option>{/if}<option value="codex">Codex</option></select></label>
  {/if}
  {#if info.roles?.length}
    <label><span class="muted">{t("Роль")}</span>
      <select bind:value={form.role} onchange={() => { if (!modesOf(form.role).includes(form.mode)) form.mode = "manual"; }}><option value="">{t("звичайний агент")}</option>{#each info.roles.filter((r) => !r.hidden) as r (r.id)}<option value={r.id}>{r.title}</option>{/each}</select></label>
    {#if form.role}<p class="muted">{roleOf(form.role)?.note ?? ""} {t("Змінити роль потім не можна: відкрийте нову розмову.")}</p>{/if}
    {#if fresh === "codex" && form.role === "watcher"}<p class="hint">{t("Codex читає файли лише командами, а команд ця роль не має: наглядач у Codex бачить дім і журнали Mozok, але не файли на комп'ютері.")}</p>
    {:else if fresh === "codex" && picked?.own && !picked.cli?.includes("shell") && picked.cli?.includes("files")}<p class="hint">{t("Codex читає файли лише командами, а команд ця роль не має: файлів на комп'ютері він не побачить.")}</p>
    {:else if fresh === "codex" && picked?.own && picked.cli?.some((c) => c === "shell" || c === "edit")}<p class="hint">{t("У Codex роль питає про кожну команду й правку, на яку ви не дали сталого дозволу, навіть якщо в ній вибрано не питати.")}</p>
    {:else if fresh === "codex" && form.role === "maker"}<p class="hint">{t("Codex читає файли командами, тож майстер питатиме вас і про читання.")}</p>{/if}
  {/if}
  <label><span class="muted">{t("Модель")}</span>
    <select bind:value={form.model} onchange={() => { if (!offer(fresh, form.model).efforts.includes(form.effort)) form.effort = ""; }}><option value="">{t("типова")}</option>{#each offer(fresh, form.model).models as m (m.id)}<option value={m.id}>{m.title}</option>{/each}</select></label>
  <label><span class="muted">{t("Зусилля")}</span>
    <select bind:value={form.effort}><option value="">{t("типове")}</option>{#each offer(fresh, form.model).efforts as e (e)}<option value={e}>{effortName(e)}</option>{/each}</select></label>
  <label><span class="muted">{t("Режим дозволів")}</span>
    <select bind:value={form.mode}>{#each modesOf(form.role) as m (m)}<option value={m}>{modeName(m, fresh)}</option>{/each}</select></label>
  {#if !form.role || info.roles?.find((r) => r.id === form.role)?.snapshot}<label class="check" title={t("Разом із першим повідомленням агент отримає коротку довідку: що зараз не так, які оновлення чекають, що сталося за добу. Її текст буде видно у стрічці.")}>
    <input type="checkbox" bind:checked={form.snapshot} /> <span>{t("Дати агентові знімок стану дому на початку")}</span></label>{/if}
  <div class="row"><Button kind="accent" onclick={oncreate}>{t("Почати")}</Button><Button kind="ghost" onclick={oncancel}>{t("Скасувати")}</Button></div>
  {#if fresh === "codex" && info.codex?.problem}<p class="hint" role="status">{info.codex.problem}</p>{/if}
  <p class="muted">{form.role ? t("Агент працює через {cli} під вашою підпискою; із серверів MCP має лише Mozok. Інструкції робочої теки ({files}) він бачить.", { cli: cli(fresh), files: fresh === "codex" ? "AGENTS.md" : t("CLAUDE.md, пам'ять") }) : t("Агент працює через {cli} під вашою підпискою; правила й сервери MCP — ті самі, що в його терміналі.", { cli: cli(fresh) })}</p>
</div>

<style>
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  .hint { margin: 0; padding: var(--s2) var(--s3); border-radius: var(--r-s); font-size: var(--f-xs); background: color-mix(in oklch, var(--warn) 14%, transparent); box-shadow: inset 2px 0 0 var(--warn); }
  select, input { background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
  .check { display: flex; align-items: center; gap: var(--s2); }
  .newform { padding: var(--s5); display: grid; gap: var(--s3); max-width: 520px; }
  .newform label { display: grid; gap: 4px; font-size: var(--f-xs); }
  .newform .row { display: flex; gap: var(--s2); }
  @media (max-width: 760px) {
    .newform { overflow-y: auto; }
  }
</style>
