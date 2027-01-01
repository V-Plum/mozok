// PIN власника в браузері (AH-317): ядро відповідає «pin» на зміну, яку може зробити лише власник, — питаємо його один раз
// і повторюємо запит. Ключ відкритих прав живе лише в пам'яті сторінки: перечитали її — PIN знову.
export const pin = $state({ asking: false, open: false });   // open — чи є ключ (чи він іще діє, знає лише ядро)
let key = "";
let asked: Promise<boolean> | null = null;
let answer: (ok: boolean) => void = () => {};

export const ownerKey = () => key;

/** Права закрито: самим власником або ядром після чверті години без змін. */
export function forgetPin(): void {
  key = "";
  pin.open = false;
}
/** Чи можна повторити запит, якому відмовлено з ключем `used`. Кілька відмов одразу — одне запитання. */
export function askPin(used: string): Promise<boolean> {
  if (key && key !== used) return Promise.resolve(true);      // поки цей запит ішов, PIN уже ввели
  forgetPin();
  pin.asking = true;
  return (asked ??= new Promise<boolean>((done) => (answer = done)));
}
/** Вікно PIN закрилось: з ключем від ядра або ні з чим. */
export function pinDone(got: string): void {
  if (got) { key = got; pin.open = true; }
  pin.asking = false;
  asked = null;
  answer(!!got);
}
