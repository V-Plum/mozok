// Меню правої кнопки у вікні застосунку (AH-250): лише те, що Mozok справді може зробити з елементом.
// Типове меню WebView («Друкувати», «Оновити», «Зберегти як») у вікні не показується взагалі.
// У звичайному браузері нічого не чіпаємо: там меню належить браузеру користувача.
import { N } from "./i18n.mark";

export interface MenuItem { label: string; run: () => void | Promise<void>; disabled?: boolean }
type Provider = (target: Element) => MenuItem[];

/** Невдача, про яку меню каже своїми словами (текст — ключ перекладу). Інші винятки = «буфер недоступний». */
export class MenuError extends Error {}

const providers = new WeakMap<Element, Provider>();

/** Для {@attach menu(…)}: елемент сам каже, що з ним можна зробити. Найближчий до місця клацання має слово. */
export function menu(provide: Provider) {
  return (node: Element) => {
    providers.set(node, provide);
    return () => { providers.delete(node); };
  };
}

const TEXT_INPUTS = new Set(["text", "search", "url", "tel", "email", "password", "number", ""]);

function editable(el: Element | null): HTMLElement | null {
  const e = el?.closest("input, textarea, [contenteditable=''], [contenteditable='true'], [contenteditable='plaintext-only']");
  if (!e) return null;
  if (e instanceof HTMLInputElement && !TEXT_INPUTS.has((e.getAttribute("type") ?? "").toLowerCase())) return null;
  return e as HTMLElement;
}

/** Виділений у полі текст; null — поле не каже, що виділено (числові поля й пошта в Chromium). */
function selected(el: HTMLElement): string | null {
  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
    try {
      if (el.selectionStart === null) return null;
      return el.value.slice(el.selectionStart, el.selectionEnd ?? el.selectionStart);
    } catch { return null; }
  }
  return String(getSelection() ?? "");
}

/** Текст у буфер обміну. Без захищеного контексту (сторінка сервера по HTTP) — старим способом. Невдача — виняток. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard) {
    try { return await navigator.clipboard.writeText(text); } catch { /* нижче — запасний шлях */ }
  }
  const sel = getSelection();
  const ranges = sel ? Array.from({ length: sel.rangeCount }, (_, i) => sel.getRangeAt(i)) : [];
  const back = document.activeElement as HTMLElement | null;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.readOnly = true;                       // на телефоні не викликає клавіатуру
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } finally {
    ta.remove();
    back?.focus?.({ preventScroll: true });
    if (sel && ranges.length) { sel.removeAllRanges(); for (const r of ranges) sel.addRange(r); }
  }
  if (!ok) throw new Error("copy refused");
}

/** Чи можна прочитати буфер: без цього пункту «Вставити» немає (Ctrl+V працює завжди). */
export const canPaste = () => typeof navigator !== "undefined" && !!navigator.clipboard?.readText;

/** Вставити в поле те саме, що вставив би Ctrl+V: поле спершу отримує подію paste (розмови так приймають знімки
 *  екрана й файли), і лише якщо воно її не забрало — текст, командою, щоб працювали прив'язка й «скасувати». */
async function pasteInto(el: HTMLElement): Promise<void> {
  const data = new DataTransfer();
  let text = "";
  try {
    for (const item of await navigator.clipboard.read()) {
      for (const type of item.types) {
        const blob = await item.getType(type);
        if (type === "text/plain") text = await blob.text();
        else if (type.startsWith("image/")) data.items.add(new File([blob], "clipboard." + type.slice(6).replace("jpeg", "jpg"), { type }));
      }
    }
  } catch {
    text = await navigator.clipboard.readText();       // немає read() або в буфері те, чого він не віддає
  }
  // Файли, скопійовані в Провіднику, сторінці через цей шлях не видно: кажемо про це, а не мовчимо.
  if (!text && !data.items.length) throw new MenuError(N("У буфері немає тексту чи зображення. Файли вставляйте через Ctrl+V."));
  if (text) data.setData("text/plain", text);
  el.focus({ preventScroll: true });
  const taken = !el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  if (!taken && text) document.execCommand("insertText", false, text);
}

function fieldItems(el: HTMLElement): MenuItem[] {
  const ro = (el as HTMLInputElement).readOnly || (el as HTMLInputElement).disabled;
  const secret = el instanceof HTMLInputElement && el.type === "password";
  const sel = selected(el);
  const has = el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement ? el.value !== "" : (el.textContent ?? "") !== "";
  const none = sel === null ? !has : !sel;           // поле не каже, що виділено, — не вгадуємо, команда розбереться сама
  const act = (cmd: string) => () => {
    el.focus({ preventScroll: true });
    if (!document.execCommand(cmd) && cmd !== "selectAll") throw new Error(cmd + " refused");
  };
  const items: MenuItem[] = [];
  if (!secret) {                                      // пароль у буфер не йде: цих пунктів там просто немає
    if (!ro) items.push({ label: N("Вирізати"), run: act("cut"), disabled: none });
    items.push({ label: N("Копіювати"), run: act("copy"), disabled: none });
  }
  if (!ro && canPaste()) items.push({ label: N("Вставити"), run: () => pasteInto(el) });
  items.push({ label: N("Виділити все"), run: act("selectAll"), disabled: !has });
  return items;
}

/** Текст блока без службових дрібниць усередині (кнопка «копіювати» і назва мови над кодом). */
function blockText(block: HTMLElement): string {
  const chrome = [...block.querySelectorAll<HTMLElement>("button, .lang, [aria-hidden='true']")];
  const was = chrome.map((n) => n.style.display);
  chrome.forEach((n) => (n.style.display = "none"));   // innerText рахує лише те, що показано, і зберігає рядки
  try { return block.innerText.trim(); } finally { chrome.forEach((n, i) => (n.style.display = was[i])); }
}

async function copyImage(img: HTMLImageElement): Promise<void> {
  // Малюємо сам елемент, а не качаємо його адресу: мініатюри — це blob:, а політика вмісту (AH-259) дозволяє
  // сторінці з'єднання лише з ядром. Свої зображення полотна не «забруднюють».
  const canvas = document.createElement("canvas");
  canvas.width = img.naturalWidth;
  canvas.height = img.naturalHeight;
  let png: Blob;
  try {
    canvas.getContext("2d")!.drawImage(img, 0, 0);
    png = await new Promise<Blob>((ok, no) => canvas.toBlob((b) => (b ? ok(b) : no(new Error("no image"))), "image/png"));
  } catch {
    throw new MenuError(N("Не вдалося прочитати зображення."));
  }
  await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
}

/** Що показати для місця клацання. Порожній список — меню не буде. */
export function itemsFor(target: Element): MenuItem[] {
  for (let el: Element | null = target; el; el = el.parentElement) {
    const p = providers.get(el);
    if (p) {
      const own = p(target);
      if (own.length) return own;
    }
  }
  const field = editable(target);
  if (field) return fieldItems(field);
  const items: MenuItem[] = [];
  // Виділення рахується лише тоді, коли клацнули по ньому: інакше «Копіювати» взяло б текст з іншого місця.
  const sel = getSelection();
  const text = sel && !sel.isCollapsed && sel.containsNode(target, true) ? String(sel) : "";
  if (text.trim()) items.push({ label: N("Копіювати"), run: () => copyText(text) });
  const link = target.closest("a[href]") as HTMLAnchorElement | null;
  if (link && /^https?:/i.test(link.href)) items.push({ label: N("Копіювати посилання"), run: () => copyText(link.href) });
  if (target instanceof HTMLImageElement && target.naturalWidth && typeof ClipboardItem !== "undefined" && "clipboard" in navigator) {
    items.push({ label: N("Копіювати зображення"), run: () => copyImage(target) });
  }
  // Блок, який можна виділити (повідомлення, вивід, код): без виділення пропонуємо скопіювати його цілком.
  const block = target.closest<HTMLElement>("pre, .selectable");
  if (block && !text.trim() && block.innerText.trim()) items.push({ label: N("Копіювати все"), run: () => copyText(blockText(block)) });
  return items;
}
