/* Service worker: кэширует статику и страницы-оболочки, API — всегда сеть. */

const CACHE_NAME = "dod-shell-v2";
const STATIC_ASSETS = [
    "/static/css/brand.css",
    "/static/css/app.css",
    "/static/js/app.js",
    "/static/js/route.js",
    "/static/js/admin.js",
    "/static/js/vendor/htmx.min.js",
    "/static/brand/logo.png",
    "/static/brand/logo-mark.png",
    "/static/brand/mascot.png",
    "/static/brand/pattern.png",
    "/static/brand/favicon.png",
    "/static/icons/icon-192.png",
    "/static/icons/icon-512.png",
    "/static/fonts/NotoSans-Regular.ttf",
    "/static/fonts/NotoSans-SemiBold.ttf",
    "/static/fonts/NotoSans-Bold.ttf",
    "/static/fonts/Oswald-SemiBold.ttf"
];

self.addEventListener("install", event => {
    event.waitUntil(
        caches
            .open(CACHE_NAME)
            .then(cache => cache.addAll(STATIC_ASSETS))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener("activate", event => {
    event.waitUntil(
        caches
            .keys()
            .then(keys =>
                Promise.all(
                    keys
                        .filter(key => key !== CACHE_NAME)
                        .map(key => caches.delete(key))
                )
            )
            .then(() => self.clients.claim())
    );
});

function isCacheableRequest(request) {
    if (request.method !== "GET") {
        return false;
    }
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) {
        return false;
    }
    if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/admin")) {
        return false;
    }
    if (url.pathname.startsWith("/s/")) {
        return false;
    }
    return (
        url.pathname.startsWith("/static/") ||
        ["/", "/block1", "/schedule", "/route"].includes(url.pathname)
    );
}

self.addEventListener("fetch", event => {
    const request = event.request;
    if (!isCacheableRequest(request)) {
        return;
    }
    const url = new URL(request.url);

    if (url.pathname.startsWith("/static/")) {
        event.respondWith(
            caches.match(request).then(cached => {
                if (cached) {
                    return cached;
                }
                return fetch(request).then(response => {
                    if (response && response.ok) {
                        const copy = response.clone();
                        caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
                    }
                    return response;
                });
            })
        );
        return;
    }

    if (request.mode === "navigate") {
        event.respondWith(
            fetch(request)
                .then(response => {
                    if (response && response.ok) {
                        const copy = response.clone();
                        caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
                    }
                    return response;
                })
                .catch(() =>
                    caches.match(request).then(cached => {
                        if (cached) {
                            return cached;
                        }
                        return caches.match("/");
                    })
                )
        );
    }
});
