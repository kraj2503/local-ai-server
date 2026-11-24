
const CACHE_NAME = "home-ai-pwa-v1";

self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("push", (event) => {
  event.waitUntil(
    (async () => {
      let payload = {};

      try {
        payload = event.data ? event.data.json() : {};
      } catch {
        payload = {
          title: "Home AI",
          body: event.data ? event.data.text() : "You have a new notification.",
        };
      }

      const title = payload.title || "Home AI";
      const notificationId = payload.notification_id || payload.id || null;

      const options = {
        body: payload.body || "You have a new notification.",
        icon: "/icons/icon.svg",
        badge: "/icons/icon.svg",
        tag: notificationId || undefined,
        silent: false,
        renotify: false,
        data: {
          url: payload.data?.url || payload.url || "/",
          notificationId,
        },
      };

      await self.registration.showNotification(title, options);
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();

  const destination = new URL(
    event.notification.data?.url || "/",
    self.location.origin,
  ).href;

  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({
        type: "window",
        includeUncontrolled: true,
      });

      for (const client of windows) {
        if (client.url.startsWith(self.location.origin) && "focus" in client) {
          await client.focus();
          if ("navigate" in client) {
            await client.navigate(destination);
          }
          return;
        }
      }

      await self.clients.openWindow(destination);
    })(),
  );
});

