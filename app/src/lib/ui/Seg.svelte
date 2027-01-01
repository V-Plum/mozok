<script lang="ts" generics="T extends string | boolean">
  let { value = $bindable(), options, label, onchange, disabled = false }: {
    value: T; options: readonly (readonly [T, string])[]; label: string;
    onchange?: (v: T) => void; // якщо задано — значення міняє власник (напр. після відповіді системи)
    disabled?: boolean;
  } = $props();
  let box = $state<HTMLElement>();
  // На телефоні довгий ряд прокручується: обране завжди на видноті.
  $effect(() => {
    void value;
    const on = box?.querySelector<HTMLElement>(".on");
    if (!box || !on || box.scrollWidth <= box.clientWidth) return;
    box.scrollLeft = on.offsetLeft - box.offsetLeft - (box.clientWidth - on.offsetWidth) / 2;
  });
</script>

<div class="seg" bind:this={box} role="radiogroup" aria-label={label}>
  {#each options as [id, text] (id)}
    <button type="button" role="radio" aria-checked={value === id} class={{ on: value === id }} {disabled}
            onclick={() => (onchange ? onchange(id) : (value = id))}>{text}</button>
  {/each}
</div>

<style>
  .seg { display: inline-flex; padding: 3px; gap: 2px; border-radius: 999px; background: var(--hover); }
  button {
    padding: var(--s1) var(--s3); min-height: 28px; border: 0; border-radius: 999px; background: none;
    color: var(--muted); transition: background var(--t-fast) var(--ease), color var(--t-fast);
  }
  button:hover { color: var(--text); }
  @media (max-width: 760px) {     /* вкладки й перемикачі під палець; довгий ряд прокручується, а не ламає сторінку */
    .seg { max-width: 100%; overflow-x: auto; scrollbar-width: none; }
    button { flex: 1 0 auto; min-height: 38px; white-space: nowrap; }
  }
  .on { background: rgb(var(--surface) / 0.95); color: var(--text); box-shadow: 0 0 0 1px var(--line), 0 1px 3px rgb(0 0 0 / 0.12); }
</style>
