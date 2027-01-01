<script lang="ts">
  // Налаштування → «Цей пристрій»: під яким іменем і з якими правами цей браузер ходить до Mozok.
  import { core, logout, ownerClose, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { pin } from "$lib/ownerPin.svelte";
  import { push, pushOff } from "$lib/push.svelte";
  import Button from "$lib/ui/Button.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  /** Від'єднатись самому: спершу прибрати й підписку на сповіщення з браузера. */
  async function leave() {
    if (push.on) await pushOff().catch(() => {});
    await logout();
  }
  const lock = () => ownerClose().then(() => toast(true, t("Закрито: перед наступною зміною Mozok спитає PIN.")), (e) => toast(false, why(e, t("Ядро не відповіло."))));
</script>

<article class="card glass-2 rise form">
  <h3>{t("Цей пристрій")}</h3>
  <div class="field">
    <span>{core.web.name}
      <span class="muted">· {core.web.owner ? t("пристрій власника") : core.web.level === "full" ? t("повний рівень") : core.web.can_act ? t("перегляд і дії") : t("лише перегляд")}</span>
    </span>
    <Button onclick={leave}>{t("Від'єднати")}</Button>
  </div>
  <p class="muted">
    {core.web.owner
      ? t("Може все, що й вікно застосунку. Перед змінами в налаштуваннях Mozok питає PIN власника.")
      : core.web.level === "full"
      ? t("Небезпечні завдання, токен Telegram і керування доступом — лише у вікні застосунку на комп'ютері {host}.", { host: core.web.host })
      : core.web.can_act
        ? t("Розмови й термінал агентів цьому пристрою закриті. Дати повний рівень можна у вікні застосунку на комп'ютері {host}: Налаштування → Доступ із мережі.", { host: core.web.host })
        : t("Дозволити дії з цього пристрою можна у вікні застосунку на комп'ютері {host}: Налаштування → Доступ із мережі.", { host: core.web.host })}
  </p>
  {#if pin.open}
    <div class="field"><span>{t("Права власника зараз відкрито")}</span><Button onclick={lock}>{t("Закрити")}</Button></div>
  {/if}
</article>

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
</style>
