<script lang="ts">
  // Роль розмови не підтверджено печаткою (AH-326): агент не запускається, доки людина не скаже, що це за розмова.
  import { t } from "$lib/i18n.svelte";
  import Button from "$lib/ui/Button.svelte";
  let { role, post }: { role?: string; post: (body: Record<string, unknown>) => Promise<boolean> } = $props();
  let busy = $state(false);
  async function confirm() {
    busy = true;
    await post({ confirm: role ?? "" });
    busy = false;
  }
</script>

<div class="unsure" role="alert">
  <p>{role ? t("Mozok не може підтвердити, що роль цієї розмови — «{role}»: запис про неї змінено не через Mozok або його відновлено з давнішої копії. Агент не запускається.", { role })
    : t("Mozok не може підтвердити, що ця розмова звичайна, без ролі: запис про неї змінено не через Mozok або його відновлено з давнішої копії. Агент не запускається.")}</p>
  <Button {busy} onclick={confirm}>{role ? t("Так, роль правильна") : t("Так, це звичайна розмова")}</Button>
</div>

<style>
  .unsure { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--s3); padding: var(--s3) var(--s4); }
  p { margin: 0; flex: 1 1 20em; }
</style>
