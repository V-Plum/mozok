/** Пам'ять агента (AH-231): places — робочі теки, з якими працює Mozok; listed — чи є запис у переліку, який агент читає на старті. */
export type MemoryItem = { file: string; title: string; description: string; type: string; changed: number; size: number; listed: boolean; text: string };
export type MemoryInfo = {
  claude?: boolean; codex?: { on: boolean | null; part?: "" | "old" | "unused"; folder: string } | null; // AH-347
  places: { id: string; cwd: string; count: number }[]; place: string | null; items: MemoryItem[];
  removed: { id: string; file: string; title: string; at: number }[];
  skipped: number; moved: boolean; long: boolean;       // файли в підтеках; пам'ять перенесено налаштуванням; перелік довший, ніж агент читає
};
export type MemoryRecord = { file: string; title: string; hook: string; description: string; described: boolean; type: string; body: string; sha: string; path: string; listed: boolean; previous: { at: number; body: string; title: string | null; hook: string | null; description: string } | null };
