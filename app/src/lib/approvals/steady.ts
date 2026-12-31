// Картки запитів ростуть самі: приходять наслідки, друга думка, сусідній запит. Кнопка «Дозволити» тоді зсувається просто
// під пальцем. Клік одразу після зсуву не рахується — на жодній картці, бо зсуваються й ті, що нижче (AH-236).
const SETTLE = 500; // мс
let moved = 0;

export function steady(card: HTMLElement) {
  let height = 0;
  const watch = new ResizeObserver(() => {
    if (card.offsetHeight === height) return;
    height = card.offsetHeight;
    moved = performance.now();
  });
  // detail = 0 — клавіатура: фокус їде разом із кнопкою, тож промаху немає
  const guard = (e: MouseEvent) => {
    if (e.detail === 0 || performance.now() - moved > SETTLE) return;
    e.stopPropagation();
    e.preventDefault();
  };
  watch.observe(card);
  card.addEventListener("click", guard, true);
  return { destroy() { watch.disconnect(); card.removeEventListener("click", guard, true); moved = performance.now(); } };
}
