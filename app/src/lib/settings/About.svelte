<script lang="ts">
  // Про застосунок: версія, оновлення самого Mozok.
  import { t } from "$lib/i18n.svelte";
  import { shell } from "$lib/shell.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import Button from "$lib/ui/Button.svelte";
  import Mark from "$lib/ui/Mark.svelte";
  import Seg from "$lib/ui/Seg.svelte";
  import { checkUpdate, installUpdate, retrySkipped, upd } from "$lib/update.svelte";
</script>

<article class="card glass-2 rise form" style:--i={4}>
  <h3>{t("Про застосунок")}</h3>
  <div class="field">
    <span class="num ver"><Mark size={48} /><span>Mozok {upd.version}
      <span class="muted">
        {#if upd.status === "checking"}· {t("перевіряю оновлення…")}
        {:else if upd.status === "none"}· {t("це найновіша версія")}
        {:else if upd.status === "available"}· {t("є версія {v}", { v: upd.next })}
        {:else if upd.status === "installing"}· {t("завантажую {p}%", { p: Math.round(upd.progress * 100) })}
        {:else if upd.status === "skipped"}· {t("версію {v} пропущено: після неї ядро на цьому комп'ютері не запускалось", { v: upd.next })}
        {:else if upd.status === "error"}· {t("не вдалося перевірити оновлення")}
        {/if}
      </span></span>
    </span>
    {#if upd.status === "available"}
      <Button kind="accent" onclick={installUpdate}>{t("Оновити й перезапустити")}</Button>
    {:else if upd.status === "skipped"}
      <Button onclick={retrySkipped}>{t("Спробувати її ще раз")}</Button>
    {:else if upd.status !== "installing" && upd.status !== "command"}
      <Button busy={upd.status === "checking"} onclick={checkUpdate}>{t("Перевірити оновлення")}</Button>
    {/if}
  </div>
  {#if upd.status === "available" && upd.notes}
    <p class="muted notes selectable">{upd.notes}</p>
  {/if}
  {#if upd.status === "command"}
  <p class="muted selectable">{shell.mode?.here?.service
    ? t("Службу й це вікно оновлює одна команда в терміналі: sudo mozok update. Підпис нової версії вона перевіряє сама.")
    : t("Нову версію вікна беруть зі сторінки випусків: github.com/V-Plum/mozok/releases, файл mozok-desktop_amd64.deb.")}</p>
  {#if shell.mode?.here?.service && upd.version && shell.mode.here.service !== upd.version}
    <p class="muted">{t("Зараз версії різні: служба {s}, вікно {v}. Команда їх зрівняє.", { s: shell.mode.here.service, v: upd.version })}</p>
  {/if}
  {:else}
  <div class="field"><span>{t("Встановлювати оновлення самостійно")}</span>
    <Seg bind:value={prefs.autoUpdate} label={t("Автооновлення")} options={[[true, t("Так")], [false, t("Ні")]]} />
  </div>
  <p class="muted">{t("Оновлення підписані; застосунок перевіряє підпис перед встановленням. Ядро оновлюється окремо.")}</p>
  {/if}
  <p class="muted selectable">{t("© 2026 Vadym Slyva (Plum). Усі права захищено.")}</p>
</article>

<style>
  h3 { font-size: var(--f-m); font-weight: 600; }
  .notes { white-space: pre-wrap; }
  .ver { display: flex; align-items: center; gap: var(--s3); }
  .card { border-radius: var(--r-m); overflow: hidden; }
  .form { padding: var(--s4); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s3); }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; }
  @media (max-width: 760px) {
    .field { flex-wrap: wrap; }
  }
</style>
