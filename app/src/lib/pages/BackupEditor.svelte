<script lang="ts">
  // Налаштування однієї копії (AH-179): що, куди, коли й скільки зберігати.
  import { backupProbe, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { BackupDest, BackupRecord, BackupsInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { info, rec, saving, onsave, onremove, oncancel }: {
    info: BackupsInfo; rec?: BackupRecord; saving: boolean;
    onsave: (r: BackupRecord) => void; onremove?: (r: BackupRecord) => void; oncancel: () => void;
  } = $props();

  const KEEP = { archive: { count: 7 }, mirror: {}, restic: { daily: 7, weekly: 4, monthly: 6 } } as Record<BackupRecord["type"], Record<string, number>>;
  // Форма живе окремо від запису: сторінка оновлює його щоп'ять секунд.
  const start = (() => rec)();
  const init = (() => info.defaults)();
  let title = $state(start?.title ?? "");
  let type = $state<BackupRecord["type"]>(start?.type ?? "archive");
  let sources = $state((start?.sources ?? [init?.source ?? ""]).join("\n"));
  let kind = $state<"path" | "ssh">(start?.dest.kind ?? "path");
  let path = $state(start?.dest.path ?? "");
  let host = $state(start?.dest.kind === "ssh" ? start.dest.host : "");
  let every = $state<"daily" | "weekly">(start?.schedule.weekly ? "weekly" : "daily");
  let day = $state(start?.schedule.weekly?.split(" ")[0] ?? "sun");
  let time = $state(start?.schedule.daily ?? start?.schedule.weekly?.split(" ")[1] ?? "04:30");
  let keep = $state<Record<string, number>>({ ...KEEP.archive, ...KEEP.restic, ...start?.keep });
  let gb = $state(start?.max_gb ?? init?.max_gb.archive ?? 3);
  let exclude = $state((start?.exclude ?? []).join("\n"));
  let probing = $state(false);
  let found = $state<{ ok: boolean; result: string } | null>(null);

  const DAYS = $derived([["mon", t("понеділок")], ["tue", t("вівторок")], ["wed", t("середа")], ["thu", t("четвер")], ["fri", t("п'ятниця")], ["sat", t("субота")], ["sun", t("неділя")]]);
  const about = $derived(type === "archive" ? t("Щоразу один стиснений файл. Просто забрати й відкрити будь-де.")
    : type === "mirror" ? t("Точна копія теки. Видалене в оригіналі зникне й тут, історії версій немає.")
    : t("Історія версій: зберігаються лише зміни. Пароль сховища лежить поруч із ним: хто має доступ до цієї теки, прочитає копію."));
  const dest = $derived<BackupDest>(kind === "ssh" && type === "archive" ? { kind: "ssh", host: host.trim(), path: path.trim() } : { kind: "path", path: path.trim() });
  const ready = $derived(!!title.trim() && !!sources.trim() && !!path.trim() && !!time && (dest.kind === "path" || !!host.trim()));

  function pickType(v: BackupRecord["type"]) {
    type = v;
    gb = info.defaults?.max_gb[v] ?? gb;
    if (v !== "archive") kind = "path";
    found = null;
  }
  async function probe() {
    probing = true;
    found = null;
    try {
      found = await backupProbe(dest);
    } catch (e) {
      found = { ok: false, result: why(e, t("Ядро не відповіло.")) };
    } finally {
      probing = false;
    }
  }
  function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!ready) return;
    const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);
    onsave({
      ...(start?.id ? { id: start.id } : {}), title: title.trim(), type, sources: lines(sources), dest,
      schedule: every === "daily" ? { daily: time } : { weekly: `${day} ${time}` },
      keep: Object.fromEntries(Object.keys(KEEP[type]).map((k) => [k, Number(keep[k])])), max_gb: Number(gb), exclude: lines(exclude),
    });
  }
</script>

<form onsubmit={submit}>
  <h3>{start ? t("Налаштування копії") : t("Нова копія")}</h3>
  {#if !start}
    <div class="field"><span>{t("Тип")}</span>
      <Seg value={type} label={t("Тип")} onchange={pickType} options={[["archive", t("Архів")], ["mirror", t("Дзеркало")], ["restic", "restic"]] as const} /></div>
  {/if}
  <p class="muted">{about}</p>
  <label class="field"><span>{t("Назва")}</span><input bind:value={title} maxlength="60" spellcheck="false" /></label>
  <label class="field top"><span>{t("Що копіювати")}<small class="muted">{t("по одній теці на рядок")}</small></span>
    <textarea bind:value={sources} rows={Math.min(6, sources.split("\n").length)} spellcheck="false"></textarea></label>
  {#if type === "archive"}
    <div class="field"><span>{t("Куди")}</span>
      <Seg bind:value={kind} label={t("Куди")} options={[["path", t("Тека або мережеве сховище")], ["ssh", t("Інший комп'ютер через SSH")]] as const} /></div>
  {/if}
  {#if dest.kind === "ssh"}
    <label class="field"><span>{t("Комп'ютер")}</span><input bind:value={host} placeholder="homeassistant" spellcheck="false" autocomplete="off" /></label>
  {/if}
  <label class="field"><span>{dest.kind === "ssh" ? t("Тека на ньому") : t("Тека для копій")}</span>
    <input bind:value={path} placeholder={dest.kind === "ssh" ? "/share/backup" : "\\\\NAS\\Backup\\Mozok"} spellcheck="false" autocomplete="off" oninput={() => (found = null)} /></label>
  <div class="field"><span></span>
    <div class="line"><Button busy={probing} disabled={!path.trim()} onclick={probe}>{t("Перевірити місце")}</Button>
      {#if found}<span class={["found", { bad: !found.ok }]}>{found.result}</span>{/if}</div></div>
  <div class="field"><span>{t("Коли")}</span>
    <div class="line">
      <Seg bind:value={every} label={t("Коли")} options={[["daily", t("Щодня")], ["weekly", t("Щотижня")]] as const} />
      {#if every === "weekly"}<select bind:value={day} aria-label={t("День тижня")}>{#each DAYS as [id, name] (id)}<option value={id}>{name}</option>{/each}</select>{/if}
      <input class="short" type="time" bind:value={time} aria-label={t("Час")} />
    </div></div>
  {#if type === "archive"}
    <label class="field"><span>{t("Скільки архівів зберігати")}</span><input class="short num" type="number" min="1" max="365" bind:value={keep.count} /></label>
  {:else if type === "restic"}
    <div class="field"><span>{t("Скільки зберігати")}</span>
      <div class="line">
        <label class="mini"><input class="short num" type="number" min="0" max="999" bind:value={keep.daily} />{t("днів")}</label>
        <label class="mini"><input class="short num" type="number" min="0" max="999" bind:value={keep.weekly} />{t("тижнів")}</label>
        <label class="mini"><input class="short num" type="number" min="0" max="999" bind:value={keep.monthly} />{t("місяців")}</label>
      </div></div>
  {/if}
  <label class="field"><span>{t("Запобіжник, ГБ")}<small class="muted">{type === "archive" ? t("більший архів не передається") : t("більше нових даних за раз — копію зупинено")}</small></span>
    <input class="short num" type="number" min="0.1" max="10000" step="0.1" bind:value={gb} /></label>
  <label class="field top"><span>{t("Не копіювати сюди")}<small class="muted">{t("додатково до спільного переліку")}</small></span>
    <textarea bind:value={exclude} rows={Math.min(8, exclude.split("\n").length + 1)} spellcheck="false" placeholder="*.log"></textarea></label>
  <div class="line end">
    {#if start && onremove}<Button kind="ghost" onclick={() => onremove(start)}>{t("Прибрати копію…")}</Button><span class="gap"></span>{/if}
    <Button kind="ghost" onclick={oncancel}>{t("Скасувати")}</Button>
    <Button kind="accent" busy={saving} disabled={!ready}>{start ? t("Зберегти") : t("Додати")}</Button>
  </div>
</form>

<style>
  form { display: grid; gap: var(--s3); }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  p { margin: 0; font-size: var(--f-xs); }
  .field { display: grid; grid-template-columns: minmax(150px, 220px) 1fr; align-items: center; gap: var(--s2) var(--s4); min-height: 32px; justify-items: start; }
  .field.top { align-items: start; }
  .field > span { display: grid; gap: 2px; }
  small { font-size: var(--f-xs); }
  .line { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2) var(--s3); }
  .end { justify-content: flex-end; }
  .gap { flex: 1; }
  .mini { display: inline-flex; align-items: center; gap: var(--s2); }
  .found { font-size: var(--f-xs); color: var(--ok); overflow-wrap: anywhere; }
  .found.bad { color: var(--warn); }
  input, textarea, select {
    width: 100%; box-sizing: border-box; min-height: 32px; padding: var(--s1) var(--s3); border: 0; border-radius: var(--r-s); background: var(--hover); color: var(--text);
    box-shadow: inset 0 0 0 1px var(--line); font: inherit; user-select: text; -webkit-user-select: text;
  }
  textarea { padding: var(--s2) var(--s3); resize: vertical; font: 12px/1.6 "Cascadia Mono", Consolas, monospace; }
  input:focus, textarea:focus, select:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input.short { width: 92px; }
  input[type="time"] { width: 104px; }
  select { width: auto; }
  option { background: rgb(var(--surface)); color: var(--text); }
  @media (max-width: 760px) { .field { grid-template-columns: 1fr; } }
</style>
