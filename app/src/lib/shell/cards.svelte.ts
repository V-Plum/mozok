// Картки «Огляду»: порядок і видимість (AH-197), що розгорнуто, які показати зараз.
import { core } from "$lib/core.svelte";
import { prefs } from "$lib/prefs.svelte";

const isAlert = (g: { state: string }) => g.state === "warn" || g.state === "crit";
const autoOpen: Record<string, boolean> = {}; // картки, які розгорнула сама система через проблему

// Свій порядок цього вікна головніший; доки його немає, діє спільний з адаптації (AH-197).
class Cards {
  open = $state<Record<string, boolean>>({});
  onlyProblems = $state(false);
  arrange = $state(false); // режим «Налаштувати картки»: порядок і видимість
  own = $derived(prefs.groupOrder.length > 0 || prefs.groupHidden.length > 0);
  order = $derived(this.own ? prefs.groupOrder : (core.state?.adapt?.order ?? []));
  hidden = $derived(this.own ? prefs.groupHidden : (core.state?.adapt?.hidden ?? []));
  ordered = $derived.by(() => {
    const rank = (id: string) => { const i = this.order.indexOf(id); return i < 0 ? 1e6 : i; };
    return (core.state?.groups ?? []).map((g, i) => ({ g, i })).sort((a, b) => rank(a.g.id) - rank(b.g.id) || a.i - b.i).map((x) => x.g);
  });
  // Схована картка повертається сама, щойно в ній проблема: сховати можна вигляд, а не тривогу.
  shown = $derived(this.ordered.filter((g) => this.arrange || !this.tucked(g) && (!this.onlyProblems || g.state !== "ok")));

  // Сховане людиною повертається з проблемою; сховане агентом — щойно картка перестає бути зеленою.
  tucked = (g: { id: string; state: string }) => this.hidden.includes(g.id) && (this.own ? !isAlert(g) : g.state === "ok");
  move(id: string, by: number) {
    const ids = this.ordered.map((g) => g.id);
    const i = ids.indexOf(id), j = i + by;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    this.keep(ids, this.hidden);
  }
  toggle(id: string) {
    this.keep(this.ordered.map((g) => g.id), this.hidden.includes(id) ? this.hidden.filter((x) => x !== id) : [...this.hidden, id]);
  }
  /** Людина розгорнула чи згорнула сама: система її вибір більше не міняє. */
  flip(id: string) { this.open[id] = !this.open[id]; delete autoOpen[id]; }
  private keep(order: string[], hidden: string[]) {
    prefs.groupHidden = [...hidden];
    prefs.groupOrder = [...order];
  }
}
export const cards = new Cards();

/** Викликати під час створення головної сторінки: картки стежать за проблемами, навіть коли «Огляд» не відкрито. */
export function watchCards() {
  // Картки з проблемами розкриваються самі; закриту вручну не чіпаємо.
  $effect(() => {
    // Картка розгортається сама лише на справжню проблему (не на «ще не перевірено» після запуску ядра)
    // і сама ж згортається, коли проблема минула; те, що розгорнув чи згорнув власник, лишається як є.
    for (const g of core.state?.groups ?? []) {
      const alert = g.state === "warn" || g.state === "crit";
      if (alert && cards.open[g.id] === undefined) { cards.open[g.id] = true; autoOpen[g.id] = true; }
      else if (!alert && autoOpen[g.id]) { delete cards.open[g.id]; delete autoOpen[g.id]; }
    }
  });
}
