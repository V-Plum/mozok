// Короткі повідомлення в кутку вікна. Вдалі зникають самі, помилка чекає, поки її закриють.
export const toasts = $state<{ list: { id: number; ok: boolean; text: string }[] }>({ list: [] });

export function toast(ok: boolean, text: string) {
  const id = Date.now() + Math.random();
  toasts.list.push({ id, ok, text });
  if (ok) setTimeout(() => drop(id), 5000);
}

export function drop(id: number) {
  toasts.list = toasts.list.filter((x) => x.id !== id);
}
