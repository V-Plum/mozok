<script lang="ts">
  // Експорт (AH-228): спершу показуємо, що саме піде назовні.
  import { t } from "$lib/i18n.svelte";
  import { copyText } from "$lib/menu";
  import Button from "$lib/ui/Button.svelte";

  let { exported, toast }: { exported: { name: string; text: string; messages: number; hidden: number }; toast: (ok: boolean, text: string) => void } = $props();

  function save() {
    const url = URL.createObjectURL(new Blob([exported.text], { type: "text/markdown;charset=utf-8" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: exported.name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
</script>

<div class="export">
  <p class="muted">{t("Повідомлень: {n}. Приховано місць, схожих на паролі й ключі: {h}. Вивід інструментів не включено. Імена, адреси й назви файлів лишаються. Перегляньте текст, перш ніж ділитися: автоматична перевірка може щось пропустити.", { n: exported.messages, h: exported.hidden })}</p>
  <textarea readonly value={exported.text} aria-label={t("Текст експорту")} spellcheck="false"></textarea>
  <div class="row"><Button kind="accent" onclick={save}>{t("Зберегти файл")}</Button><Button onclick={() => copyText(exported.text).then(() => toast(true, t("Скопійовано."))).catch(() => toast(false, t("Не вдалося скопіювати.")))}>{t("Копіювати")}</Button></div>
</div>

<style>
  textarea { flex: 1; resize: none; background: var(--hover); border: 0; border-radius: 16px; padding: 9px 14px; color: var(--text); font: inherit; font-size: var(--f-m); line-height: 1.4; box-shadow: inset 0 0 0 1px var(--line); max-height: 220px; }
  textarea:focus { outline: none; box-shadow: inset 0 0 0 1.5px var(--accent); }
  .export { display: grid; gap: var(--s3); padding: 0 var(--s2); }
  .export p { font-size: var(--f-s); margin: 0; }
  .export textarea { width: 100%; height: min(48vh, 420px); max-height: none; resize: none; font: 12px/1.5 ui-monospace, Consolas, monospace; border-radius: var(--r-s); padding: var(--s3); border: 0; background: var(--hover); user-select: text; -webkit-user-select: text; }
  .export .row { display: flex; gap: var(--s2); }
  @media (max-width: 760px) {
    textarea { min-width: 0; min-height: 44px; }
  }
</style>
