/* "Show QR" modal: a floating button (or press Q) opens a big scannable QR of the report form. The URL never changes. */
(function () {
  var link = location.origin + "/report";
  var css = document.createElement("style");
  css.textContent =
    "#qr-fab{position:fixed;right:16px;bottom:16px;z-index:2147483000;font:600 13px/1 system-ui,sans-serif;letter-spacing:.06em;" +
    "padding:11px 16px;border-radius:999px;border:1px solid #ffffff55;background:#111c;color:#fff;cursor:pointer;backdrop-filter:blur(6px)}" +
    "#qr-fab:hover{background:#000}" +
    "#qr-modal{position:fixed;inset:0;z-index:2147483001;display:none;align-items:center;justify-content:center;background:#000d}" +
    "#qr-modal.open{display:flex}" +
    "#qr-card{background:#fff;color:#111;border-radius:20px;padding:28px 28px 20px;text-align:center;max-width:min(92vw,640px);font-family:system-ui,sans-serif}" +
    "#qr-card img{display:block;width:min(78vw,60vh,520px);height:auto;image-rendering:pixelated;margin:0 auto}" +
    "#qr-card h2{margin:0 0 14px;font-size:22px}#qr-card p{margin:14px 0 0;font:600 15px/1.3 ui-monospace,monospace;word-break:break-all}" +
    "#qr-card small{display:block;margin-top:8px;color:#666}";
  document.head.appendChild(css);

  var fab = document.createElement("button");
  fab.id = "qr-fab"; fab.type = "button"; fab.textContent = "QR";
  fab.setAttribute("aria-label", "Show the QR code to report a problem");

  var modal = document.createElement("div");
  modal.id = "qr-modal"; modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true");
  modal.innerHTML = '<div id="qr-card"><h2>Scan to report a problem</h2><img src="/qr.png" alt="QR code for the report form">' +
    "<p></p><small>Click anywhere or press Esc to close</small></div>";
  modal.querySelector("p").textContent = link;

  function open() { modal.classList.add("open"); }
  function close() { modal.classList.remove("open"); }
  fab.addEventListener("click", open);
  modal.addEventListener("click", close);
  document.addEventListener("keydown", function (e) {
    var t = e.target && e.target.tagName;
    if (t === "INPUT" || t === "TEXTAREA" || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "Escape") close();
    else if (e.key === "q" || e.key === "Q") modal.classList.contains("open") ? close() : open();
  });
  document.body.appendChild(fab);
  document.body.appendChild(modal);
})();
