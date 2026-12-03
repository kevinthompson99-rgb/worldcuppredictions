// Bump this on every deploy that changes the cached shell — a byte-for-byte
// diff in this file is what makes the browser notice an update is available.
const CACHE_NAME = "leprem-shell-v6";

// Change this whenever sw.js changes, so the file always differs byte for byte and the
// browser installs it. It is also shown on the Notifications page (bottom line), which
// tells you which worker a phone is really running.
const SW_VERSION = "2026-12-03-diag";

const APP_SHELL_URLS = [
  "/static/manifest.json",
  "/static/icons/apple-touch-icon-v3.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  // Take over as soon as installed, instead of waiting for every window to close
  // (an installed iOS web app is often suspended rather than closed).
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL_URLS))
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key)))
    ).then(() => self.clients.claim())
  );
});

// Pages: always straight to the network and never cached. Almost every page
// carries a form with a CSRF token, and a cached copy replays a stale token.
// Static assets: cache-first, since they only change on deploy and a fresh
// CACHE_NAME clears stale copies anyway.
self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.mode === "navigate") return;

  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.match(request).then(
        (cached) =>
          cached ||
          fetch(request).then((response) => {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
            return response;
          })
      )
    );
  }
});

// The Players page's refresh button sends this when it finds a waiting worker
// — without it, a waiting worker sits idle until every open tab is closed.
self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
  // The Notifications page asks which worker version is running.
  if (event.data && event.data.type === "GET_VERSION" && event.ports && event.ports[0]) {
    event.ports[0].postMessage({ version: SW_VERSION });
  }
});

// TEMP diagnostic push handler (revert with the "TEMP diagnostic service worker" commit).
// Shows what the worker actually receives: raw event.data text, version and scope.
self.addEventListener("push", function(event) {
  event.waitUntil((function () {
    var raw = null;
    var errText = "";
    try {
      raw = event.data ? event.data.text() : null;
    } catch (err) {
      errText = " | error: " + (err && err.message ? err.message : String(err));
    }
    var title = "DIAG push ran";
    var body = "v=" + SW_VERSION + " | scope=" + self.registration.scope + " | " +
      (raw === null ? "event.data is null" : "len " + raw.length + ": " + raw.slice(0, 80)) + errText;
    return self.registration.showNotification(title, { body: body });
  })());
});

self.addEventListener("notificationclick", function(event) {
  event.notification.close();
  // The page sets the icon badge to the real unread count once it loads, so it is
  // not cleared here.
  var data = event.notification.data || {};
  var url = new URL(data.url || "/", self.location.origin).href;
  // clients.openWindow() alone often just re-focuses an already-open PWA window on
  // iOS instead of navigating it - explicitly find an existing window and navigate
  // it first, falling back to opening a new one only if none is open.
  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (clientList) {
      for (var i = 0; i < clientList.length; i++) {
        var client = clientList[i];
        if ("focus" in client) {
          var focused = client.focus();
          if ("navigate" in client) {
            return client.navigate(url).then(function () { return focused; }).catch(function () { return focused; });
          }
          return focused;
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(url);
      }
    })
  );
});
