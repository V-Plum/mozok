<script module lang="ts">
  import type { TelegramInfo } from "$lib/types";

  // Живе, поки відкрите вікно: недописаний токен не губиться, коли перейшли в інший розділ.
  let tg = $state<TelegramInfo | null>(null);
  let tgToken = $state("");
  let tgChat = $state("");
  let tgBusy = $state(false);
</script>

<script lang="ts">
  // Бот сповіщень: куди слати, токен, чат. Рядки картки «Сповіщення».
  import { core, remote, saveTelegram, telegram } from "$lib/core.svelte";
  import { lang, t } from "$lib/i18n.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast, onrequest }: { toast: (ok: boolean, text: string) => void; onrequest: (id: string) => void } = $props();

  async function tgSave(body: Parameters<typeof saveTelegram>[0], done: string) {
    tgBusy = true;
    try {
      tg = await saveTelegram(body);
      tgToken = "";
      tgChat = "";
      toast(true, done);
    } catch (e) {
      toast(false, e instanceof Error ? e.message : t("Не вдалося зберегти."));
    } finally {
      tgBusy = false;
    }
  }
  $effect(() => {
    void lang(); // налаштування Telegram приходять від ядра вибраною мовою
    if (core.online && !remote()) telegram().then((info) => (tg = info)).catch(() => {});
  });
</script>

{#if tg}
  <h4>Telegram</h4>
  <p class="muted selectable num">
    {#if tg.source === "app"}
      {t("Бот {bot}, чат {chat}, токен {hint}.", { bot: tg.bot ?? "", chat: tg.chat_id, hint: tg.token_hint })}
    {:else if tg.source === "legacy"}
      {t("Працює з налаштуваннями з плагіна дому: чат {chat}, токен {hint}.", { chat: tg.chat_id, hint: tg.token_hint })}
    {:else}
      {t("Не налаштовано: сповіщення в Telegram не надходять.")}
    {/if}
  </p>
  <div class="field"><span>{t("Куди слати")}</span>
    <Seg value={tg.route} label={t("Маршрут сповіщень")}
         options={[["ha", t("Через Home Assistant")], ["direct", t("Напряму в Telegram")]]}
         onchange={(v: string) => v !== tg?.route && tgSave({ route: v }, t("Маршрут змінено."))} />
  </div>
  <p class="muted">
    {tg.route === "ha"
      ? t("Сповіщення розсилає Home Assistant; напряму в Telegram іде лише «Home Assistant не відповідає».")
      : t("Усі сповіщення йдуть одразу в чат Telegram, без Home Assistant.")}
  </p>
  <label class="field"><span>{t("Токен бота")}</span>
    <input type="password" bind:value={tgToken} autocomplete="off" spellcheck="false"
           placeholder={tg.token_hint ? t("без змін") : "123456789:AA…"} />
  </label>
  <label class="field"><span>{t("Чат або канал")}</span>
    <input type="text" bind:value={tgChat} autocomplete="off" spellcheck="false"
           placeholder={tg.chat_id || "-1001234567890"} />
  </label>
  <div class="row">
    {#if tg.source === "app"}
      <Button kind="ghost" disabled={tgBusy} onclick={() => tgSave({ reset: true }, t("Повернуто старі налаштування."))}>
        {t("Повернути старі")}
      </Button>
    {/if}
    <div class="grow"></div>
    {#if tg.configured && core.actions["telegram.test"]}
      <Button busy={core.running["telegram.test"]} onclick={() => onrequest("telegram.test")}>{t("Надіслати тестове")}</Button>
    {/if}
    <Button kind="accent" busy={tgBusy} disabled={!tgToken.trim() && !tgChat.trim()}
            onclick={() => tgSave({ token: tgToken.trim() || undefined, chat_id: tgChat.trim() || undefined }, t("Збережено. Токен перевірено в Telegram."))}>
      {t("Зберегти")}
    </Button>
  </div>
  <p class="muted">
    {t("Токен дає @BotFather.")} {tg.secure_store
      ? t("Він зберігається у сховищі облікових даних Windows, а не у файлі.")
      : t("Сховище облікових даних недоступне — зберегти токен не вийде.")}
  </p>
{/if}

<style>
  .grow { flex: 1; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  h4 { margin: var(--s2) 0 0; font-size: var(--f-s); font-weight: 600; }
  .row { display: flex; align-items: center; gap: var(--s2); }
  input[type="text"], input[type="password"] {
    width: 300px; min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); box-shadow: inset 0 0 0 1px var(--line); user-select: text; -webkit-user-select: text;
    transition: box-shadow var(--t-fast) var(--ease);
  }
  input[type="text"]:focus, input[type="password"]:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
    input[type="text"], input[type="password"] { width: 100%; min-height: 40px; }
  }
</style>
