/* Kitchen app service worker (see ordering/kitchen_app.py).

   It only steps in when a kitchen PAGE is opened (a "navigation") and the network
   fails: then it shows a small "No connection" page that retries by itself.
   It does NOT touch the 5-second order refreshes, button presses or anything else:
   those always go straight to the server. Nothing is ever stored (no cache),
   so the kitchen never sees old orders. */

const OFFLINE_PAGE = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>No connection</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 0; min-height: 100vh; display: flex;
           align-items: center; justify-content: center; background: #fafafa; color: #222; text-align: center; }
    main { max-width: 420px; padding: 24px; }
    h1 { font-size: 1.5rem; margin: 0 0 8px; }
    p { color: #55625b; }
    button { min-height: 48px; padding: 0 20px; border-radius: 10px; border: 0; background: #0e6b57;
             color: #fff; font: inherit; font-weight: 700; cursor: pointer; }
  </style>
</head>
<body>
  <main>
    <h1>No connection</h1>
    <p>This tablet can't reach the internet, so new orders can't come in right now.
       Check the Wi-Fi. This page tries again every 10 seconds.</p>
    <button type="button" onclick="location.reload()">Try again now</button>
  </main>
  <script>
    setInterval(function () { location.reload(); }, 10000);
    window.addEventListener("online", function () { location.reload(); });
  </script>
</body>
</html>`;

self.addEventListener("install", () => {
  // Use a new version of this file straight away instead of waiting for every tab to close.
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  // Everything except opening a page goes to the network as normal, untouched.
  if (event.request.mode !== "navigate") return;
  event.respondWith(
    fetch(event.request).catch(() =>
      new Response(OFFLINE_PAGE, {
        status: 503,
        headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
      })
    )
  );
});
