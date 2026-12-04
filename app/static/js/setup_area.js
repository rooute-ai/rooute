/* Admin setup: choose the municipality centre with a fixed pin and a live radius circle. */
(function () {
  "use strict";

  var mapEl = document.getElementById("area-map");
  if (!mapEl) return;

  var latInput = document.getElementById("area-lat");
  var lngInput = document.getElementById("area-lng");
  var radiusInput = document.getElementById("radius");
  var coordsText = document.getElementById("area-coords");
  var radiusLabel = document.getElementById("area-radius-label");

  var initLat = parseFloat(latInput.value);
  var initLng = parseFloat(lngInput.value);
  var hasInitial = !isNaN(initLat) && !isNaN(initLng);

  var map = L.map("area-map", { zoomControl: true, attributionControl: true })
    .setView(hasInitial ? [initLat, initLng] : [20, 0], hasInitial ? 11 : 2);

  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);

  var circle = L.circle(map.getCenter(), {
    radius: parseFloat(radiusInput.value) * 1000,
    color: "#0E0E0E", weight: 1.5, dashArray: "4 6",
    fillColor: "#FF1F1F", fillOpacity: 0.12
  }).addTo(map);

  function sync() {
    var c = map.getCenter();
    var km = parseFloat(radiusInput.value);
    latInput.value = c.lat.toFixed(6);
    lngInput.value = c.lng.toFixed(6);
    circle.setLatLng(c);
    circle.setRadius(km * 1000);
    coordsText.textContent = c.lat.toFixed(5) + ", " + c.lng.toFixed(5);
    radiusLabel.textContent = "Radius " + km + " km";
  }

  map.on("move", sync);
  radiusInput.addEventListener("input", sync);
  sync();
})();
