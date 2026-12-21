// Minimal service worker: its presence satisfies the installability criteria
// of Chromium-based browsers so the journal can be added to the home screen
// as an application. It caches nothing and interferes with no request —
// fetches without a respondWith call fall through to the network untouched,
// which matters because the transcript polls for live updates.
self.addEventListener('fetch', () => {});
