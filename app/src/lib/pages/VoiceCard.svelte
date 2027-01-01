<script lang="ts">
  // Налаштування → Голос (AH-196). Верх картки — спільне для дому (його тримає сервер): хто відповідає,
  // чим розпізнавати й озвучувати. Низ — лише для цього комп'ютера (його тримає оболонка): клавіші, мікрофон.
  import { onMount } from "svelte";
  import { core, isWeb, remote, voiceInfo, voiceSet, voiceTurn, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { inShell, shell } from "$lib/shell.svelte";
  import type { VoiceInfo, VoiceLocal, VoiceProvider } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";
  import { follow, listenNow, stopAudio, voice, voiceLocal, voiceLocalSet } from "$lib/voice.svelte";

  // agents = false: говорити нема з ким, але клавіші й активатор цього комп'ютера ще можуть бути ввімкнені — звідси їх вимикають
  let { toast, agents = true }: { toast: (ok: boolean, text: string) => void; agents?: boolean } = $props();

  let info = $state<VoiceInfo | null>(null);
  let local = $state<VoiceLocal | null>(null);
  let busy = $state(false);
  let key = $state("");
  let words = $state("");
  let trying = $state(false);
  let catching = $state(false); // чекаємо на комбінацію клавіш

  const stt = $derived(info?.stt.providers.find((p) => p.id === info!.stt.provider));
  const tts = $derived(info?.tts.providers.find((p) => p.id === info!.tts.provider));
  const set = $derived(local?.settings);
  const noMic = $derived(!!local && !local.mic_default && !local.mics.length);

  onMount(async () => {
    try {
      info = await voiceInfo();
      words = info.words.join(", ");
    } catch {
      info = null; // ядро старіше за цю сторінку або мовчить
    }
    if (inShell) local = await voiceLocal().catch(() => null);
  });

  async function save(body: Record<string, unknown>, done = "") {
    if (busy) return;
    busy = true;
    try {
      info = await voiceSet(body);
      words = info.words.join(", ");
      if (done) toast(true, done);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  async function saveKey(p: VoiceProvider, value: string) {
    await save({ provider: p.id, key: value }, value ? t("Ключ збережено.") : t("Ключ прибрано."));
    key = "";
  }
  function saveWords() {
    const list = words.split(/[,\n]/).map((w) => w.trim()).filter(Boolean);
    if (list.join("|") !== info!.words.join("|")) void save({ words: list });
  }
  async function tryVoice() {
    trying = true;
    try {
      await follow(await voiceTurn({ say: t("Це Mozok. Так звучатиме моя відповідь.") }, shell.mode?.device || ""));
    } catch (e) {
      toast(false, why(e, t("Озвучити не вдалося.")));
    } finally {
      trying = false;
    }
  }

  async function saveLocal(change: (s: VoiceLocal["settings"]) => void) {
    if (!local) return;
    const next = $state.snapshot(local.settings);
    change(next);
    try {
      local = await voiceLocalSet(next);
    } catch {
      toast(false, t("Не вдалося зберегти налаштування на цьому комп'ютері."));
    }
  }
  /** Комбінація з події клавіатури у вигляді, який розуміє оболонка: «Control+Alt+Space». */
  function combo(e: KeyboardEvent): string | null {
    if (["Control", "Shift", "Alt", "Meta"].includes(e.key)) return null; // ще тримають лише модифікатор
    const mods = [e.ctrlKey && "Control", e.altKey && "Alt", e.shiftKey && "Shift", e.metaKey && "Super"].filter(Boolean) as string[];
    // Без модифікатора — лише функціональні клавіші: інакше літера перестане друкуватись у всіх програмах.
    if (!mods.length && !/^F\d{1,2}$/.test(e.code)) return null;
    return [...mods, e.code].join("+");
  }
  function catchKeys(e: KeyboardEvent) {
    if (!catching) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Escape") { catching = false; return; }
    const keys = combo(e);
    if (!keys) return;
    catching = false;
    void saveLocal((s) => { s.hotkey.keys = keys; });
  }
  /** «Control+Alt+KeyM» → «Ctrl + Alt + M». */
  function pretty(keys: string): string {
    return keys.split("+").map((k) => k.replace(/^Key|^Digit/, "").replace("Control", "Ctrl").replace("Super", "Win")
      .replace("Space", t("Пробіл")).replace("Backquote", "`")).join(" + ");
  }
  // Після кожної спроби перечитуємо стан цього комп'ютера: мікрофон могли під'єднати, активатор — занімів.
  $effect(() => {
    if (voice.phase === "idle" && voice.at && inShell) void voiceLocal().then((v) => (local = v)).catch(() => {});
  });
  const phase = $derived(({ idle: "", listening: t("Слухаю…"), thinking: voice.queued ? t("Агент ще зайнятий, звернення в черзі…") : t("Думаю…"), speaking: t("Відповідаю…") })[voice.phase]);
</script>

<svelte:window onkeydowncapture={catchKeys} />

{#if info && (agents || (inShell && set && (set.hotkey.enabled || set.wake.enabled)))}
  <article class="card glass-2 rise form">
    <h3>{t("Голос")}</h3>
    {#if !agents}
      <p class="muted">{t("Агентів вимкнено, тож відповідати на голос нема кому. Цей комп'ютер ще слухає: вимкніть клавішу й активатор нижче.")}</p>
    {:else}
    <div class="field">
      <span>{t("Голосові звернення")}
        <span class="muted block">{t("Сказати агентові й почути відповідь — з цього чи іншого комп'ютера, де відкрито Mozok.")}</span></span>
      <Seg value={info.enabled} label={t("Голосові звернення")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]} onchange={(v) => save({ enabled: v })} />
    </div>
    {#if info.enabled}
      {#if info.targets.length > 1}
        <div class="field"><span>{t("Хто відповідає")}</span>
          <Seg value={info.target} label={t("Хто відповідає")} options={info.targets.map((x) => [x.id, x.title] as const)} onchange={(v) => save({ target: v })} />
        </div>
      {/if}

      <div class="field"><span>{t("Розпізнавання мови")}</span>
        <span class="picks">
          <select value={info.stt.provider} disabled={busy} aria-label={t("Розпізнавання мови")} onchange={(e) => save({ stt: { provider: e.currentTarget.value } })}>
            {#each info.stt.providers as p (p.id)}<option value={p.id}>{p.title}</option>{/each}
          </select>
          {#if stt && stt.engines.length > 1}
            <select value={info.stt.engine} disabled={busy} aria-label={t("Модель розпізнавання")} onchange={(e) => save({ stt: { engine: e.currentTarget.value } })}>
              <option value="">{t("Типова")}</option>
              {#each stt.engines as g (g.id)}<option value={g.id}>{g.title}</option>{/each}
            </select>
          {/if}
        </span>
      </div>
      {#if stt?.note}<p class="muted">{stt.note}</p>{/if}
      {#if stt?.needs_key}
        {#if stt.has_key}
          <div class="field"><span class="muted">{t("Ключ збережено у сховищі паролів.")}</span>
            {#if !remote()}<Button kind="ghost" disabled={busy} onclick={() => saveKey(stt, "")}>{t("Прибрати ключ")}</Button>{/if}</div>
        {:else if remote()}
          <p class="muted">{t("Ключ уводить лише власник.")}</p>
        {:else}
          <form class="field" onsubmit={(e) => { e.preventDefault(); if (key.trim()) void saveKey(stt, key.trim()); }}>
            <input type="password" bind:value={key} autocomplete="off" spellcheck="false" placeholder={t("Ключ сервісу")} aria-label={t("Ключ сервісу")} />
            <Button kind="accent" {busy} disabled={!key.trim()}>{t("Зберегти ключ")}</Button>
          </form>
        {/if}
      {/if}
      {#if stt?.error}<p class="error">{stt.error}</p>{/if}

      <div class="field"><span>{t("Голос відповіді")}</span>
        <span class="picks">
          <select value={info.tts.provider} disabled={busy} aria-label={t("Голос відповіді")} onchange={(e) => save({ tts: { provider: e.currentTarget.value } })}>
            {#each info.tts.providers as p (p.id)}<option value={p.id}>{p.title}</option>{/each}
          </select>
          {#if tts && tts.engines.length > 1}
            <select value={info.tts.engine} disabled={busy} aria-label={t("Служба озвучення")} onchange={(e) => save({ tts: { engine: e.currentTarget.value } })}>
              <option value="">{t("Типова")}</option>
              {#each tts.engines as g (g.id)}<option value={g.id}>{g.title}</option>{/each}
            </select>
          {/if}
          {#if tts?.voices?.length}
            <select value={info.tts.voice ?? ""} disabled={busy} aria-label={t("Голос")} onchange={(e) => save({ tts: { voice: e.currentTarget.value } })}>
              <option value="">{t("Типовий")}</option>
              {#each tts.voices as v (v.id)}<option value={v.id}>{v.title}</option>{/each}
            </select>
          {/if}
          {#if info.tts.provider !== "none" && (!isWeb || core.web.level === "full")}<Button busy={trying} onclick={tryVoice}>{t("Послухати")}</Button>{/if}
        </span>
      </div>
      {#if tts?.note}<p class="muted">{tts.note}</p>{/if}
      {#if tts?.error}<p class="error">{tts.error}</p>{/if}

      <label class="field"><span>{t("Свої слова")}
          <span class="muted block">{t("Назви, які розпізнавання плутає: імена, кімнати, пристрої. Через кому.")}</span></span>
        <input type="text" bind:value={words} onblur={saveWords} autocomplete="off" spellcheck="false" placeholder="Zigbee2MQTT, Frigate" />
      </label>
      <p class="muted">{t("Голос не підтверджує, хто говорить: замки, ворота й сигналізацію голосом не керують, а дозволи агентам дають лише у вікні.")}</p>
    {/if}
    {/if}

    {#if inShell && local && set}
      <h4>{t("На цьому комп'ютері")}</h4>
      {#if noMic}
        <p class="muted">{t("Мікрофона не знайдено. Під'єднайте його — і він з'явиться тут; налаштувати клавіші можна вже зараз.")}</p>
      {/if}
      <div class="field"><span>{t("Гаряча клавіша")}
          <span class="muted block">{set.hotkey.mode === "hold"
            ? t("Тримайте клавіші, поки говорите. Мікрофон працює лише в цей час.")
            : t("Натисніть і говоріть: пауза завершує репліку. Мікрофон працює лише в цей час.")}</span></span>
        <Seg value={set.hotkey.enabled} label={t("Гаряча клавіша")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]}
             onchange={(v) => saveLocal((s) => { s.hotkey.enabled = v; })} />
      </div>
      {#if set.hotkey.enabled}
        <div class="field"><span>{t("Клавіші")}</span>
          <span class="picks">
            <Button kind={catching ? "accent" : undefined} onclick={() => (catching = !catching)}>{catching ? t("Натисніть комбінацію… (Esc — скасувати)") : pretty(set.hotkey.keys)}</Button>
            <Seg value={set.hotkey.mode} label={t("Як діє клавіша")} options={[["hold", t("Утримувати")], ["toggle", t("Натиснути й говорити")]]}
                 onchange={(v) => saveLocal((s) => { s.hotkey.mode = v; })} />
          </span>
        </div>
        {#if local.hotkey_error}<p class="error">{local.hotkey_error === "wayland" ? t("У сеансі Wayland програма не чує клавіш, натиснутих в інших вікнах. Працює сеанс Xorg (вибирають на екрані входу) або слово-активатор.") : t("Ці клавіші не вдалося зайняти: ймовірно, їх уже використовує інша програма. Оберіть інші.")}</p>{/if}
      {/if}
      <div class="field"><span>{t("Слово-активатор")}
          <span class="muted block">{local.wake_available
            ? t("Мікрофон слухає постійно, але звук не залишає комп'ютер, доки не прозвучить фраза: її розпізнає він сам.")
            : t("У цій збірці ще немає: поки що звертайтесь гарячою клавішею.")}</span></span>
        {#if local.wake_available}
          <Seg value={set.wake.enabled} label={t("Слово-активатор")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]}
               onchange={(v) => saveLocal((s) => { s.wake.enabled = v; })} />
        {/if}
      </div>
      {#if local.wake_available && set.wake.enabled}
        <label class="field"><span>{t("Що казати")}</span>
          <input type="text" value={set.wake.phrase} maxlength="40" autocomplete="off" spellcheck="false"
                 onchange={(e) => saveLocal((s) => { s.wake.phrase = e.currentTarget.value; })} /></label>
        {#if local.wake_error}
          <p class="error">{local.wake_error === "short" ? t("Фраза закоротка: потрібно щонайменше чотири літери.")
            : local.wake_error === "letters" ? t("У фразі є знаки, яких модель не знає: лишіть тільки літери.")
            : local.wake_error === "no_signal" ? t("Мікрофон не передає звук, тож слова-активатора не почути. Оберіть інший мікрофон нижче або в налаштуваннях звуку Windows.")
            : t("Слово-активатор не запустився.")}</p>
        {/if}
        <div class="field"><span>{t("Чутливість")}</span>
          <Seg value={String(set.wake.sensitivity)} label={t("Чутливість")} options={[["1", t("Низька")], ["3", t("Середня")], ["5", t("Висока")]]}
               onchange={(v) => saveLocal((s) => { s.wake.sensitivity = Number(v); })} />
        </div>
        <p class="muted">{t("Пробна можливість. Модель англомовна, тож фразу краще брати з двох-трьох слів («Hey Mozok», «Гей Мозок»): одне коротке слово вона плутатиме зі звичайною мовою. Не чує — підніміть чутливість; спрацьовує сама — знизьте.")}</p>
      {/if}
      {#if local.mics.length}
        <div class="field"><span>{t("Мікрофон")}</span>
          <span class="picks"><select value={set.mic} aria-label={t("Мікрофон")} onchange={(e) => saveLocal((s) => { s.mic = e.currentTarget.value; })}>
            <option value="">{local.mic_default ? t("Типовий у системі: {name}", { name: local.mic_default }) : t("Типовий у системі")}</option>
            {#each local.mics as m (m)}<option value={m}>{m}</option>{/each}
          </select></span>
        </div>
      {/if}
      <div class="field"><span>{t("Сигнали «слухаю» й «почув»")}</span>
        <Seg value={set.sounds} label={t("Сигнали")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]}
             onchange={(v) => saveLocal((s) => { s.sounds = v; })} />
      </div>
      {#if agents && info.enabled && !noMic}
        <div class="field"><span class="muted">{phase || voice.error || t("Спробувати без клавіш: скажіть коротке запитання й зробіть паузу.")}</span>
          <span class="picks">
            {#if voice.phase === "speaking"}<Button onclick={stopAudio}>{t("Зупинити")}</Button>
            {:else}<Button disabled={voice.phase === "thinking"} onclick={() => listenNow(voice.phase !== "listening")}>{voice.phase === "listening" ? t("Готово") : t("Сказати зараз")}</Button>{/if}
          </span>
        </div>
      {/if}
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  h4 { font-size: var(--f-s); font-weight: 600; color: var(--muted); margin-top: var(--s2); padding-top: var(--s3); border-top: 1px solid var(--line); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .field > span:first-child { flex: 1 1 240px; min-width: 0; }
  .picks { display: flex; gap: var(--s2); flex-wrap: wrap; align-items: center; justify-content: flex-end; }
  .block { display: block; }
  .error { color: var(--crit); }
  input, select {
    min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
  }
  input { width: min(340px, 100%); user-select: text; -webkit-user-select: text; }
  select { max-width: 240px; padding: 0 var(--s3); font-size: var(--f-s); }
  select option { background: rgb(var(--surface)); color: var(--text); }
  input:focus, select:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
</style>
