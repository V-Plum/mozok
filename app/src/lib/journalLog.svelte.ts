// Записи журналу: сторінку «Журнал» перечитує і вона сама, і виконана дія.
import { journal } from "$lib/core.svelte";
import type { JournalEntry } from "$lib/types";

export const log = $state<{ entries: JournalEntry[] }>({ entries: [] });
export async function readLog() {
  log.entries = await journal();
}
