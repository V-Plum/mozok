<script lang="ts">
  // Ролі агентів (AH-302): вбудовані — лише показ, власні — редактор. Роль тільки звужує; що саме вона обіцяє, вирішує ядро.
  import { onMount } from "svelte";
  import { slide } from "svelte/transition";
  import { core, isWeb, rolesGet, rolesPost, why } from "$lib/core.svelte";
  import { t } from "$lib/i18n.svelte";
  import { prefs } from "$lib/prefs.svelte";
  import type { ActionDef } from "$lib/types";
  import Button from "$lib/ui/Button.svelte";
  import Dialog from "$lib/ui/Dialog.svelte";
  import RoleForm from "./RoleForm.svelte";
  import type { OwnRole, RolesInfo } from "./types";

  let { toast }: { toast: (ok: boolean, text: string) => void } = $props();
  const canAct = $derived(!isWeb || core.web.level === "full");

  let info = $state<RolesInfo | null>(null);
  let error = $state("");
  let busy = $state(false);
  let form = $state<OwnRole | null>(null);
  let ask = $state<{ def: ActionDef; run: () => void } | null>(null);

  async function load() {
    try {
      info = await rolesGet();
      error = "";
    } catch (e) {
      error = why(e, t("Ядро не відповіло."));
    }
  }
  async function post(body: Record<string, unknown>, done: string) {
    ask = null;
    busy = true;
    try {
      info = await rolesPost(body);
      form = null;
      toast(true, done);
    } catch (e) {
      toast(false, why(e, t("Ядро не відповіло.")));
    } finally {
      busy = false;
    }
  }
  function has(r: OwnRole): string {
    const areas = info!.areas.filter((a) => r.areas[a.id]).map((a) => a.title + " (" + (r.areas[a.id] === "act" ? t("зі змінами") : t("лише читання")) + ")");
    return [...areas, ...info!.cli.filter((c) => r.cli.includes(c.id)).map((c) => c.title)].join(" · ");
  }
  function used(r: OwnRole): string {
    if (!r.used?.chats && !r.used?.errands) return t("Ніде не використано");
    return t("Розмов: {a}, доручень: {b}. Вилучити можна, коли роль ніде не використано.", { a: r.used.chats, b: r.used.errands });
  }
  function remove(r: OwnRole) {
    ask = {
      def: { id: r.id!, title: t("Вилучити роль"), risk: "confirm", target: r.title, running: false, summary: t("Роль зникне зі списків. Розмов і доручень із нею зараз немає.") },
      run: () => post({ remove: r.id }, t("Роль вилучено.")),
    };
  }
  onMount(load);
</script>

{#if !info}
  <p class="muted empty">{error || (core.online ? t("Завантажую…") : t("Ядро не відповідає"))}</p>
{:else if form}
  <article class="card glass-2" transition:slide={{ duration: prefs.motion ? 180 : 0 }}>
    <RoleForm {info} bind:form {busy} onsave={() => post({ save: $state.snapshot(form) }, t("Роль збережено."))} oncancel={() => (form = null)} />
  </article>
{:else}
  <article class="card glass-2 list">
    <header>
      <div class="grow">
        <h3>{t("Ролі агентів")}</h3>
        <p class="muted">{t("Роль звужує те, що агент може в розмові чи дорученні. Ширших прав, ніж у звичайного агента, вона не дає.")}</p>
      </div>
      {#if canAct && !info.detail}
        <Button kind="accent" disabled={info.own_roles.length >= info.max} onclick={() => (form = { title: "", note: "", text: "", areas: { home: "read" }, cli: [], ask: true })}>{t("Нова роль")}</Button>
      {/if}
    </header>
    {#if info.detail}
      <div class="problem" role="alert">
        <p>{info.detail}</p>
        {#if canAct && info.changed}<Button {busy} onclick={() => post({ accept: true }, t("Перелік власних ролей почато заново."))}>{t("Почати перелік заново")}</Button>{/if}
      </div>
    {/if}
    {#each info.own_roles as r (r.id)}
      <section>
        <div class="grow">
          <strong class="selectable">{r.title}</strong>
          {#if r.note}<p class="selectable">{r.note}</p>{/if}
          <p class="muted">{has(r)}{r.ask ? " · " + t("питає про кожну зміну") : ""}</p>
          <p class="muted">{used(r)}</p>
        </div>
        {#if canAct}
          <Button kind="ghost" disabled={busy} onclick={() => (form = $state.snapshot(r) as OwnRole)}>{t("Змінити")}</Button>
          <Button kind="ghost" disabled={busy || !!r.used?.chats || !!r.used?.errands} onclick={() => remove(r)}>{t("Вилучити")}</Button>
        {/if}
      </section>
    {/each}
    {#each info.builtin as r (r.id)}
      <section>
        <div class="grow"><strong>{r.title}</strong><p>{r.note}</p><p class="muted">{t("вбудована")}</p></div>
      </section>
    {/each}
  </article>
{/if}

{#if ask}
  <Dialog action={ask.def} onconfirm={() => ask?.run()} oncancel={() => (ask = null)} />
{/if}

<style>
  .card { border-radius: var(--r-m); padding: var(--s4); }
  .empty { padding: var(--s5); }
  .list { display: grid; gap: var(--s3); }
  .grow { flex: 1; min-width: 0; }
  header, section { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  section { padding-top: var(--s3); box-shadow: inset 0 1px 0 var(--line); }
  section p { margin: 2px 0 0; font-size: var(--f-s); overflow-wrap: anywhere; }
  section .muted { font-size: var(--f-xs); }
  h3 { margin: 0; font-size: var(--f-m); font-weight: 600; }
  header p { margin: 2px 0 0; font-size: var(--f-xs); }
  .problem { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; padding: var(--s3); border-radius: var(--r-s); background: color-mix(in oklch, var(--warn) 14%, transparent); box-shadow: inset 2px 0 0 var(--warn); }
  .problem p { flex: 1; margin: 0; min-width: 200px; }
</style>
