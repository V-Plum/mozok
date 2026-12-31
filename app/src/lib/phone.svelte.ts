// Вузький екран (телефон, вузьке вікно) — та сама межа, що й у стилях сторінок: 760 px (AH-213, AH-274).
import { MediaQuery } from "svelte/reactivity";

export const phone = new MediaQuery("max-width: 760px", false);
/** Сенсорний екран без миші: Enter у полі повідомлення — новий рядок, бо Shift+Enter там не набрати. */
export const touch = new MediaQuery("(hover: none) and (pointer: coarse)", false);
