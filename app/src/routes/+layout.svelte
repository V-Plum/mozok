<script lang="ts">
  import "../app.css";
  import Connect from "$lib/pages/Connect.svelte";
  import { inShell, isClient, loadMode, shell } from "$lib/shell.svelte";
  let { children } = $props();

  // Браузер, сторінка сервера в клієнті й розробка йдуть одразу в застосунок; власна сторінка
  // оболонки спершу питає роль комп'ютера.
  let ready = $state(!inShell || isClient);
  if (inShell && !isClient) {
    if (new URLSearchParams(location.search).has("setup")) {
      shell.setup = true;
      history.replaceState(null, "", location.pathname); // перезавантаження не відкриває вибір знову
    }
    loadMode().catch(() => {}).finally(() => (ready = true));
  }
  const app = $derived(!inShell || isClient || !shell.mode
    || shell.mode.role === "server");
</script>

{#if ready}
  <!-- Вибір ролі на сервері лягає поверх застосунку: той далі тримає ядро, трей і сповіщення. -->
  {#if app}{@render children()}{/if}
  {#if shell.mode && (!app || shell.setup)}<Connect />{/if}
{/if}
