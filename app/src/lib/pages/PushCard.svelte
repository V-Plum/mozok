<script lang="ts">
  // Налаштування в браузері → сповіщення на цей пристрій (AH-210).
  import { core, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { push, pushOff, pushOn, pushSet, pushTest } from "$lib/push.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  async function run(fn: () => Promise<unknown>, done = "") {
    try {
      await fn();
      if (done) toast(true, done);
    } catch (e) {
      toast(false, why(e, t("Не вдалося: браузер або його служба сповіщень не відповіли.")));
    }
  }
</script>

{#if push.ready && push.why !== "old"}
  <article class="card glass-2 rise form">
    <h3>{t("Сповіщення на цей пристрій")}</h3>
    {#if push.why === "plain"}
      <p class="muted">{t("Потрібне зашифроване з'єднання: відкрийте Mozok за адресою https.")}</p>
    {:else if push.why === "install"}
      <p>{t("На iPhone та iPad сповіщення отримує лише застосунок з екрана «Додому».")}</p>
      <p class="muted">{t("Відкрийте цю сторінку в Safari, натисніть «Поділитися» → «На екран «Додому»» і запустіть Mozok звідти. Він може попросити новий код під'єднання.")}</p>
    {:else if push.why === "none"}
      <p class="muted">{t("Цей браузер не вміє отримувати сповіщення.")}</p>
    {:else if push.why === "denied"}
      <p class="muted">{t("Сповіщення для Mozok заборонено в налаштуваннях браузера або телефона. Дозвольте їх там і відкрийте сторінку знову.")}</p>
    {:else}
      {#if push.why === "cert"}
        <p class="err">{t("Браузер не довіряє сертифікату Mozok, тому сповіщень не вмикає. Додайте сертифікат на пристрій: як саме, написано у вікні застосунку на комп'ютері {host}, Налаштування → Доступ із мережі → Шифрування.", { host: core.web.host })}
          <a href="/mozok-ca.crt">{t("Завантажити сертифікат")}</a></p>
      {/if}
      <div class="field">
        <span>{t("Надходять, навіть коли сторінку закрито")}</span>
        <Seg value={push.on} label={t("Сповіщення на цей пристрій")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]}
             onchange={(v: boolean) => !push.busy && v !== push.on && run(v ? pushOn : pushOff)} />
      </div>
      {#if push.on}
        {#if core.web.level === "full"}
          <div class="field"><span>{t("Агенти")}</span>
            <Seg value={push.what} label={t("Агенти")} options={[["all", t("Запити й завершені ходи")], ["asks", t("Лише запити агентів")]]}
                 onchange={(v: "all" | "asks") => run(() => pushSet(v, push.alerts))} />
          </div>
        {/if}
        <div class="field"><span>{t("Проблеми в домі")}</span>
          <Seg value={push.alerts} label={t("Проблеми в домі")} options={[[true, t("Увімкнено")], [false, t("Вимкнено")]]}
               onchange={(v: boolean) => run(() => pushSet(push.what, v))} />
        </div>
        <div class="field"><span class="muted">{t("Перевірити, чи доходять")}</span>
          <Button onclick={() => run(pushTest, t("Надіслано."))}>{t("Надіслати пробне")}</Button></div>
      {:else}
        <p class="muted">{t("Щоб Mozok мав іконку й відкривався окремо, виберіть у меню браузера «Додати на головний екран».")}</p>
      {/if}
      <p class="muted">{t("Сповіщення йдуть через службу виробника браузера (Google, Apple, Mozilla чи Microsoft) зашифрованими: вона бачить, коли їх надіслано, але не текст. Текст видно на заблокованому екрані, якщо телефон це дозволяє.")}</p>
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  .err { color: var(--crit); }
  a { color: var(--accent); }
</style>
