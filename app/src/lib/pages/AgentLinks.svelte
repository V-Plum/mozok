<script lang="ts">
  import { copyText } from "$lib/menu";
  // Налаштування → агенти з інших комп'ютерів (AH-169): MCP Mozok по HTTP у домашній мережі.
  // Лише у вікні застосунку: токен під'єднання показується один раз.
  import { onMount } from "svelte";
  import { agentLinks, createAgentLink, revokeAgentLink, why } from "$lib/core.svelte";
  import { locale, t } from "$lib/i18n.svelte";
  import type { AgentLink, AgentLinksInfo } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Seg from "$lib/ui/Seg.svelte";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();

  let info = $state<AgentLinksInfo | null>(null);
  let name = $state("");
  let busy = $state(false);
  let fresh = $state<{ name: string; url: string; token: string; ca: string } | null>(null); // щойно видане, разом із токеном
  let who = $state<"claude" | "codex">("claude"); // який агент на тому комп'ютері
  const command = $derived(!fresh ? "" : who === "claude" ? `claude mcp add --transport http mozok ${fresh.url} --header "Authorization: Bearer ${fresh.token}"`
    : `[mcp_servers.mozok]\nurl = "${fresh.url}"\nhttp_headers = { Authorization = "Bearer ${fresh.token}" }`);

  onMount(async () => {
    try {
      info = await agentLinks();
    } catch {
      info = null;
    }
  });

  function when(ts: number): string {
    const d = new Date(ts * 1000);
    const time = d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString()
      ? time : d.toLocaleDateString(locale(), { day: "numeric", month: "short" }) + ", " + time;
  }
  async function add() {
    busy = true;
    try {
      const r = await createAgentLink(name.trim());
      info = r;
      const url = r.urls[r.urls.length - 1] ?? "";
      fresh = { name: r.created.name, ca: r.tls ? url.replace(/\/mcp$/, "/mozok-ca.crt") : "", url, token: r.token };
      name = "";
    } catch (e) {
      toast(false, why(e, t("Не вдалося створити під'єднання: ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  async function revoke(l: AgentLink) {
    busy = true;
    try {
      info = await revokeAgentLink(l.id);
      if (fresh?.name === l.name) fresh = null;
      toast(true, t("Під'єднання відкликано. Цей агент більше не має доступу."));
    } catch (e) {
      toast(false, why(e, t("Не вдалося відкликати під'єднання: ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  function copy() {
    if (!fresh) return;
    copyText(command).then(
      () => toast(true, who === "claude" ? t("Команду скопійовано.") : t("Рядки скопійовано.")),
      () => toast(false, t("Не вдалося скопіювати.")),
    );
  }
</script>

{#if info}
  <article class="card glass-2 rise form" style:--i={5}>
    <h3>{t("Агенти з інших комп'ютерів")}</h3>
    <p class="muted">{t("Claude Code або Codex на іншому комп'ютері вдома може керувати Mozok через MCP. Дії з підтвердженням він так само просить у цьому вікні.")}</p>
    {#if !info.enabled}
      <p class="muted">{t("Запрацює, коли ввімкнете доступ із мережі.")}</p>
    {/if}
    {#each info.links as l (l.id)}
      <div class="field">
        <span>{l.name}
          <span class="muted num">· {l.used ? t("востаннє {t} з {ip}", { t: when(l.used), ip: l.ip ?? "" }) : t("ще не під'єднувався")}</span>
        </span>
        <Button disabled={busy} onclick={() => revoke(l)}>{t("Відкликати")}</Button>
      </div>
    {/each}
    {#if fresh}
      <div class="fresh">
        <div><Seg bind:value={who} options={[["claude", "Claude Code"], ["codex", "Codex"]] as const} label={t("Агент")} /></div>
        <p>{who === "claude" ? t("Виконайте цю команду на комп'ютері агента «{name}». Токен у ній показується лише зараз.", { name: fresh.name })
          : t("Додайте ці рядки в кінець файлу .codex/config.toml у теці користувача на комп'ютері агента «{name}». Токен у них показується лише зараз.", { name: fresh.name })}</p>
        <code class="selectable">{command}</code>
        {#if fresh.ca}<p class="muted">{t("З'єднання зашифроване сертифікатом Mozok. Збережіть на тому комп'ютері файл {url} і вкажіть шлях до нього у змінній середовища {env}, перш ніж запускати {cli}.", { url: fresh.ca, env: who === "claude" ? "NODE_EXTRA_CA_CERTS" : "CODEX_CA_CERTIFICATE", cli: who === "claude" ? "Claude Code" : "Codex" })}</p>{/if}
        <div class="row">
          <Button onclick={() => (fresh = null)}>{t("Готово")}</Button>
          <Button kind="accent" onclick={copy}>{who === "claude" ? t("Скопіювати команду") : t("Скопіювати рядки")}</Button>
        </div>
      </div>
    {:else}
      <div class="field">
        <input type="text" bind:value={name} maxlength="40" autocomplete="off" spellcheck="false"
               placeholder={t("Назва, наприклад «Агент на Office-PC»")} aria-label={t("Назва під'єднання")}
               onkeydown={(e) => e.key === "Enter" && name.trim() && add()} />
        <Button kind="accent" {busy} disabled={!name.trim()} onclick={add}>{t("Під'єднати агента")}</Button>
      </div>
    {/if}
  </article>
{/if}

<style>
  .card { border-radius: var(--r-m); }
  .form { display: grid; gap: var(--s3); padding: var(--s4); }
  h3 { font-size: var(--f-m); font-weight: 600; }
  .field { display: flex; align-items: center; justify-content: space-between; gap: var(--s4); min-height: 32px; flex-wrap: wrap; }
  p { margin: 0; }
  input {
    flex: 1; min-width: 220px; min-height: 32px; padding: var(--s1) var(--s4); border: 0; border-radius: 999px;
    background: var(--hover); color: var(--text); box-shadow: inset 0 0 0 1px var(--line); font: inherit;
    user-select: text; -webkit-user-select: text;
  }
  input:focus { outline: none; box-shadow: inset 0 0 0 2px var(--accent); }
  input::placeholder { color: var(--faint); }
  .fresh { display: grid; gap: var(--s3); padding: var(--s3); border-radius: var(--r-m); box-shadow: inset 0 0 0 1px var(--accent); }
  code { display: block; padding: var(--s3); border-radius: var(--r-m); background: var(--hover); font-family: "Cascadia Mono", Consolas, monospace; font-size: var(--f-s); overflow-wrap: anywhere; white-space: pre-wrap; }
  .row { display: flex; justify-content: flex-end; gap: var(--s2); }
</style>
