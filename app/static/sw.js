/* Live Link Monitor service worker: Web Push display + click-to-open. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) {
    data = { title: "Live Link Monitor", body: event.data ? event.data.text() : "" };
  }
  const title = data.title || "Your link is now WORKING!";
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || "",
    tag: data.link_id ? `link-working-${data.link_id}` : "live-link-monitor",
    data: { url: data.url || "/" },
    icon: "/favicon.svg",
    badge: "/favicon.svg",
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ("focus" in client) {
          client.navigate(url).catch(() => {});
          return client.focus();
        }
      }
      return self.clients.openWindow(url);
    })
  );
});
