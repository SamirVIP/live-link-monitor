/* Live Link Monitor service worker v3: Web Push display + click-to-open.
   Versioned so browsers fetch the update; skipWaiting + clients.claim make
   it take over immediately instead of waiting for all tabs to close. */
const SW_VERSION = "llm-sw-v3";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) {
    data = { title: "Live Link Monitor", body: event.data ? event.data.text() : "" };
  }
  const title = data.title || "Your link is now WORKING!";
  // Show synchronously — no awaited fetch before showNotification, so
  // nothing delays the notification bar. timestamp = exact detection
  // time from the server, so the bar shows when the link turned working
  // even if the push service delivered it a little later.
  const detected = data.detected_at ? Date.parse(data.detected_at) : NaN;
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || "",
    tag: data.link_id ? `link-working-${data.link_id}` : "live-link-monitor",
    renotify: true,
    timestamp: Number.isNaN(detected) ? Date.now() : detected,
    vibrate: [200, 100, 200],
    data: { url: data.url || "/", detected_at: data.detected_at || null },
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
