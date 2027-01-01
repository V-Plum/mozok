<script lang="ts">
  // Схвалення запитів агентів із Telegram (AH-170): окремий бот, приватний чат власника, дві кнопки.
  import { core, tgApprove, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import type { TgApproveInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  let info = $state<TgApproveInfo | null>(null);
  let token = $state("");
  let busy = $state<string | null>(null);
  let replacing = $state(false); // під'єднуємо іншого бота замість наявного

  $effect(() => {
    if (!core.online) return;
    const load = () => !busy && tgApprove().then((i) => !busy && (info = i)).catch(() => {}); // ядро старішої версії: картки просто немає
    load();
    const id = setInterval(load, 30000); // помилка зв'язку з ботом з'являється й минає без нас
    return () => clearInterval(id);
  });
  // Поки показано код, питаємо, чи він уже прийшов ботові.
  $effect(() => {
    if (!info?.pair?.code || info.pair.found) return; // без коду: права власника закрито, далі — кнопкою
    const id = setInterval(async () => {
      if (busy) return;
      try {
        const next = await tgApprove({}, true);
        if (!busy) info = next;
      } catch (e) {
        // Один збій мережі коду не скасовує: питаємо ядро, чи він ще чекає.
        const now = await tgApprove().catch(() => null);
        if (now && !busy) {
          info = now;
          if (!now.pair) toast(false, why(e, t("Ядро не відповіло.")));
        }
      }
    }, 3000);
    return () => clearInterval(id);
  });
  async function act(key: string, body: Parameters<typeof tgApprove>[0], done = "") {
    busy = key;
    try {
      info = await tgApprove(body);
      if (done) toast(true, done);
      return true;
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
      return false;
    } finally {
      busy = null;
    }
  }
  async function begin(e: SubmitEvent) {
    e.preventDefault();
    if (await act("token", { token: token.trim() })) token = "";
  }
  async function save() {
    if (await act("save", { save: true }, t("Під'єднано. Запити агентів приходитимуть у Telegram."))) replacing = false;
  }
</script>

{#if info && "configured" in info}
  <article class="card glass-2 rise form" style:--i={1}>
    <h3>{t("Схвалення в Telegram")}</h3>
    <p class="muted">{t("Агент просить дозволу, а ви не біля комп'ютера: запит прийде вам особисто з кнопками «Дозволити» й «Відхилити». Дозвіл разовий; «Завжди дозволяти» є лише тут, у Mozok.")}</p>
    {#if info.error}<p class="bad" role="alert">{info.error}</p>{/if}
    {#if info.pair}
      {#if info.pair.found}
        <div class="field"><span>{t("Код прийшов від «{name}». Це ви?", { name: info.pair.found })}</span>
          <span class="acts"><Button kind="ghost" disabled={!!busy} onclick={() => act("cancel", { cancel: true })}>{t("Ні, скасувати")}</Button>
            <Button kind="accent" busy={busy === "save"} disabled={!!busy} onclick={save}>{t("Так, під'єднати")}</Button></span></div>
      {:else if !info.pair.code}
        <p>{t("Код для бота чекає. Щоб побачити його й продовжити, введіть PIN власника.")}</p>
        <div class="field"><Button kind="ghost" disabled={!!busy} onclick={() => act("cancel", { cancel: true })}>{t("Скасувати")}</Button>
          <Button kind="accent" busy={busy === "show"} disabled={!!busy} onclick={() => act("show", {})}>{t("Показати код")}</Button></div>
      {:else}
        <p>{t("Відкрийте в Telegram чат із {bot}, натисніть «Start» і надішліть цей код:", { bot: info.pair.bot })} <b class="code num selectable">{info.pair.code}</b></p>
        <p class="muted" role="status">{t("Чекаю на код…")}</p>
        <div class="field"><span></span><Button kind="ghost" disabled={!!busy} onclick={() => act("cancel", { cancel: true })}>{t("Скасувати")}</Button></div>
      {/if}
    {:else if info.configured && !replacing}
      <div class="field"><span class="selectable">{t("Бот {bot}, запити отримує «{name}»", { bot: info.bot ?? "", name: info.owner ?? "" })}</span>
        <Seg value={!!info.enabled} label={t("Схвалення в Telegram")} disabled={!!busy} onchange={(v: boolean) => act("on", { enabled: v })}
             options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]} /></div>
      {#if info.enabled}
        <div class="field"><span>{t("Надсилати, якщо у вікні не вирішено")}</span>
          <Seg value={String(info.delay ?? 60)} label={t("Надсилати, якщо у вікні не вирішено")} disabled={!!busy} onchange={(v: string) => act("delay", { delay: Number(v) })}
               options={[["0", t("Одразу")], ["60", t("За 1 хв")], ["300", t("За 5 хв")]]} /></div>
        {#if info.chats !== undefined}
          <div class="field"><span>{t("Також дозволи й питання з розмов")}</span>
            <Seg value={info.chats} label={t("Також дозволи й питання з розмов")} disabled={!!busy} onchange={(v: boolean) => act("chats", { chats: v })}
                 options={[[true, t("Так")], [false, t("Ні")]]} /></div>
          <p class="muted">{t("Команда чи правка файлу надходить цілком. Задовге або схоже на таке, що містить пароль чи ключ, дозволяється лише тут, у Mozok.")}</p>
        {/if}
      {/if}
      <div class="field"><span></span><span class="acts">
        <Button kind="ghost" busy={busy === "remove"} disabled={!!busy} onclick={() => act("remove", { remove: true }, t("Від'єднано. Токен бота прибрано."))}>{t("Від'єднати")}</Button>
        <Button kind="ghost" disabled={!!busy} onclick={() => (replacing = true)}>{t("Інший бот…")}</Button>
        <Button busy={busy === "test"} disabled={!!busy} onclick={() => act("test", { test: true }, t("Надіслано. Перевірте Telegram."))}>{t("Перевірити зв'язок")}</Button>
      </span></div>
    {:else}
      <p class="muted">{t("Потрібен окремий бот: створіть його в @BotFather командою /newbot. Бот помічника чи Home Assistant не підходить, бо натискання отримує лише одна програма.")}</p>
      <form class="field" onsubmit={begin}>
        <input type="password" bind:value={token} aria-label={t("Токен бота")} placeholder="123456789:AA…" autocomplete="off" spellcheck="false" />
        <span class="acts">{#if replacing}<Button kind="ghost" disabled={!!busy} onclick={() => { replacing = false; token = ""; }}>{t("Скасувати")}</Button>{/if}
          <Button kind="accent" busy={busy === "token"} disabled={!token.trim() || !!busy}>{t("Далі")}</Button></span>
      </form>
    {/if}
    <p class="muted">{t("Текст запиту й другої думки про нього проходить через сервери Telegram.")}</p>
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  p { margin: 0; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .bad { color: var(--crit); }
  .code { font-size: 1.25rem; letter-spacing: 0.12em; }
  input { flex: 1; min-width: min(20em, 100%); background: var(--hover); border: 0; border-radius: var(--r-s); padding: 6px 10px; min-height: 32px; color: var(--text); font: inherit; box-shadow: inset 0 0 0 1px var(--line); }
</style>
