// Другий ключ пристрою в браузері (AH-317). Cookie браузер віддає будь-якому порту того самого комп'ютера, зокрема
// сторінці, яку відкрив там агент; те, що лежить у сховищі сторінки, — лише нашій адресі. Тому ядро вимагає обох.
const KEY = "mozok.device";
let kept = ""; // лише коли сховище закрите: тоді ключ живе, доки відкрита сторінка

/** Щоразу зі сховища: пристрій могли під'єднати наново в сусідній вкладці. */
export function deviceKey(): string {
  try { return localStorage.getItem(KEY) ?? kept; } catch { return kept; }
}

/** Ключ із відповіді на під'єднання; порожній — забути. */
export function keepDeviceKey(key: string): void {
  kept = "";
  try { key ? localStorage.setItem(KEY, key) : localStorage.removeItem(KEY); } catch { kept = key; }
}

/** Канал до ядра під сеансом пристрою. Заголовків сторінка для WebSocket задати не може, тож ключ іде другим у переліку
 *  протоколів; ядро відповідає лише назвою першого. */
export function deviceSocket(path: string): WebSocket {
  const key = deviceKey();
  return new WebSocket(location.origin.replace(/^http/, "ws") + path, key ? ["mozok", key] : []);
}
