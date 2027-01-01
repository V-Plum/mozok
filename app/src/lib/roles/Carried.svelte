<script lang="ts">
  // Ролі з чужого файла — цілком і до згоди (AH-350): права окремо від слів, які писала людина, щоб назва не видала себе за них.
  import { t } from "$lib/i18n.svelte";
  import type { OwnRole, RoleWords } from "./types";

  let { roles, words }: { roles: OwnRole[]; words: RoleWords } = $props();
  const can = (r: OwnRole) => [
    ...words.areas.filter((a) => r.areas[a.id]).map((a) => ({ ...a, title: a.title + " (" + (r.areas[a.id] === "act" ? t("зі змінами") : t("лише читання")) + ")" })),
    ...words.cli.filter((c) => r.cli.includes(c.id)),
  ];
</script>

{#each roles as r (r.id)}
  <section>
    <strong><bdi>{r.title}</bdi></strong>
    {#if r.note}<p class="muted"><bdi>{r.note}</bdi></p>{/if}
    <span class="muted">{t("Що дозволяє")}</span>
    <ul>
      {#each can(r) as c (c.id)}<li>{c.title}{#if c.note}<small class="muted">{c.note}</small>{/if}</li>{/each}
      <li>{r.ask ? t("Питає про кожну зміну") : t("Про кожну зміну не питає: діють і дозволи «завжди»")}</li>
    </ul>
    {#if r.text}
      <span class="muted">{t("Вказівки агентові")}</span>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <div class="text" tabindex="0" role="region" aria-label={t("Вказівки агентові")}><bdi>{r.text}</bdi></div>
    {/if}
  </section>
{/each}

<style>
  section { display: grid; gap: 2px; padding-left: var(--s3); box-shadow: inset 2px 0 0 var(--line); }
  section + :global(section) { margin-top: var(--s3); }
  p { margin: 0; }
  ul { margin: 0; padding-left: var(--s4); }
  small { display: block; }
  .text { max-height: 160px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: var(--s2) var(--s3); border-radius: var(--r-s); background: var(--hover); }
</style>
