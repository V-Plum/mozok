// Стан дому словами: великий рядок угорі «Огляду» й пояснення під ним.
import { core, isWeb } from "$lib/core.svelte";
import { t } from "$lib/i18n.svelte";

export function headline(noHome: boolean): string {
  const st = core.state;
  return !core.online && core.problem === "port" ? t("Порт ядра зайнятий іншою програмою")
      : !core.online && core.problem === "crash" ? t("Ядро не запускається")
      : !core.online && core.problem === "hung" ? t("Ядро зависло, перезапускаю")
      : !core.online && core.problem === "launch" ? t("Ядро нема чим запустити")
      : !core.seen ? t("Під'єднуюсь до ядра…")
      : !core.online ? (isWeb && core.web.host ? t("Сервер {name} не відповідає", { name: core.web.host }) : t("Ядро не відповідає"))
      : !st?.problems && noHome ? t("Під'єднайте Home Assistant")
      : st?.hold && !st.problems ? st.hold.title + "…"
      : !st || (st.state === "unknown" && st.core.uptime_sec < 180) ? t("Перевіряю дім…")
      : st.problems === 0 ? t("Усе гаразд")
      : st.problems === 1 ? t("Одна проблема") : t("Проблем: {n}", { n: st.problems });
}
export function subline(noHome: boolean): string {
  const st = core.state;
  return !core.online && core.problem === "port" ? t("Ядро не може зайняти {url}: там відповідає інша програма або адреса недоступна. Закрийте ту програму — Mozok запустить ядро сам. Доти вартовий, завдання й сповіщення не працюють.", { url: core.info.url })
      : !core.online && core.problem === "crash" ? t("Ядро кілька разів поспіль завершилось одразу після запуску; пробую далі, з паузами.") + (core.crash ? " " + t("Останнє повідомлення ядра: {text}", { text: core.crash }) : "") + " " + (core.rollback ? t("Це почалось після оновлення: можна повернути версію {v}, з якої оновлювались.", { v: core.rollback }) : t("Якщо це почалось після оновлення, встановіть попередню версію зі сторінки випусків."))
      : !core.online && core.problem === "hung" ? t("Процес ядра працював, але три хвилини не відповідав. Mozok завершив його й запускає знову.")
      : !core.online && core.problem === "launch" ? t("Не знайдено Python або файли ядра: встановлення неповне, або їх прибрав антивірус. Встановіть Mozok ще раз; пробую знову щопівхвилини.") + (core.rollback ? " " + t("Це сталося одразу після оновлення — можна повернути попередню версію кнопкою нижче.") : "")
      : !core.seen ? ""
      : !core.online && isWeb ? t("Можливо, комп'ютер вимкнено, він перезавантажується або з Mozok на ньому вийшли. Пробую знову кожні кілька секунд.")
      : !core.online ? t("Вартовий, завдання й сповіщення зараз не працюють. Пробую під'єднатись знову.")
      : st && st.problems > 0 ? t("Картки з проблемами розкрито нижче.")
      : st?.hold ? st.hold.detail
      : noHome ? t("Поки що Mozok стежить лише за цим комп'ютером і мережею.")
      : !st || (st.state === "unknown" && st.core.uptime_sec < 180) ? t("Перша перевірка триває до хвилини.")
      : t("Вартовий стежить за домом. Проблем не знайдено.");
}
