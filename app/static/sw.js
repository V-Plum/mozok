// Сповіщення на телефон (AH-210). Лише вони: сторінок цей скрипт не перехоплює й нічого не зберігає,
// тож застосунок завжди показує те, що віддає ядро.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data.json(); } catch {}
  // Показуємо завжди, навіть коли сторінка відкрита: iOS забирає дозвіл у тих, хто отримує сповіщення мовчки.
  e.waitUntil(self.registration.showNotification(String(m.title || "Mozok"), {
    body: String(m.body || ""), tag: String(m.tag || "mozok"), renotify: true, icon: "/icon-192.png", badge: "/badge-96.png",
    data: { page: m.page === "overview" ? "overview" : "inbox" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const page = (e.notification.data || {}).page || "inbox";
  e.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const w = open.find((c) => c.visibilityState === "visible") || open[0];
    if (w) {
      try { await w.focus(); w.postMessage({ mozok: "go", page }); return; } catch {}
    }
    await self.clients.openWindow("/?page=" + page);
  })());
});
