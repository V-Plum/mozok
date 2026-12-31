// Фокус вікна підтвердження: він у вікні, а не на тому, що під ним, — інакше Enter натискав би кнопку сторінки. Стає на саме
// вікно (чи його поле), не на кнопку: випадковий Enter нічого не підтверджує. Tab із вікна не виходить; після закриття вертається.
export function modal(node: HTMLElement) {
  const back = document.activeElement as HTMLElement | null;
  (node.querySelector("input") ?? node).focus({ preventScroll: true });
  return () => { if (!document.activeElement || document.activeElement === document.body || node.contains(document.activeElement)) back?.focus?.({ preventScroll: true }); };
}
export function trap(e: KeyboardEvent) {
  if (e.key !== "Tab") return;
  const all = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>("button:not(:disabled), input")];
  const first = all[0], last = all[all.length - 1], at = document.activeElement;
  if (!first) { e.preventDefault(); return; }
  if (e.shiftKey ? at === first || at === e.currentTarget : at === last) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
}
