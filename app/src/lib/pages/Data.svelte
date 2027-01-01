<script lang="ts">
  // Дані (AH-160): модель будинку, колектор поведінки і його база. Сторінка тримає вкладку й те, що вкладкам спільне.
  import { dataModel } from "$lib/data";
  import DataCollector from "$lib/pages/DataCollector.svelte";
  import DataModel from "$lib/pages/DataModel.svelte";
  import DataStore from "$lib/pages/DataStore.svelte";
  import type { ModelInfo } from "$lib/types";

  // Вкладку тримає сторінка-власник: перемикач стоїть у рядку заголовка, а не окремим рядком.
  let { toast, start = "", tab = $bindable("model") }: {
    toast: (ok: boolean, text: string) => void; start?: string; tab?: "model" | "collector" | "store";
  } = $props();
  // pre: вкладку обрано до того, як самі вкладки почнуть завантажувати своє.
  $effect.pre(() => {
    if (start === "model" || start === "collector" || start === "store") tab = start;
  });
  let model = $state<ModelInfo | null>(null);
  let busy = $state("");
  async function loadModel() {
    try {
      model = await dataModel();
    } catch {}
  }
</script>

<!-- Усі три живуть постійно й самі ховають розмітку: фільтри й незбережені налаштування переживають перехід між вкладками. -->
<DataModel active={tab === "model"} bind:model bind:busy load={loadModel} {toast} />
<DataCollector active={tab === "collector"} bind:busy {toast} />
<DataStore active={tab === "store"} {model} bind:busy {loadModel} {toast} />
