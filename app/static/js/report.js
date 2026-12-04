/* Citizen report form: photo preview, location (GPS, then drag the map under a fixed pin), submit gating. */
(function () {
  "use strict";

  var form = document.getElementById("report-form");
  if (!form) return;

  var latInput = document.getElementById("lat");
  var lngInput = document.getElementById("lng");
  var accInput = document.getElementById("accuracy");
  var coordsText = document.getElementById("coords-text");
  var accText = document.getElementById("accuracy-text");
  var submitBtn = document.getElementById("submit-btn");
  var submitLabel = document.getElementById("submit-label");
  var locateBtn = document.getElementById("locate-btn");
  var locateLabel = document.getElementById("locate-label");
  var photoInput = document.getElementById("photo-input");
  var photoPreview = document.getElementById("photo-preview");
  var photoDrop = document.getElementById("photo-drop");

  var hasPhoto = false;
  var hasLocation = false;

  /* ---- Photo ---- */
  photoInput.addEventListener("change", function () {
    var file = photoInput.files && photoInput.files[0];
    if (!file) {
      hasPhoto = false;
      photoDrop.classList.remove("has-photo");
      photoPreview.hidden = true;
    } else {
      var url = URL.createObjectURL(file);
      photoPreview.onload = function () { URL.revokeObjectURL(url); };
      photoPreview.src = url;
      photoPreview.hidden = false;
      photoDrop.classList.add("has-photo");
      hasPhoto = true;
    }
    refresh();
  });

  /* ---- Map: the report location is the centre under the fixed pin ---- */
  var startWithSaved = latInput.value && lngInput.value;
  var startLat = startWithSaved ? parseFloat(latInput.value) : 20;
  var startLng = startWithSaved ? parseFloat(lngInput.value) : 0;
  var startZoom = startWithSaved ? 17 : 2;

  var map = L.map("map", { zoomControl: true, attributionControl: true })
    .setView([startLat, startLng], startZoom);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);

  // The user has positioned the map: from now on the centre is the report location.
  function adoptCentre() {
    var c = map.getCenter();
    latInput.value = c.lat.toFixed(6);
    lngInput.value = c.lng.toFixed(6);
    hasLocation = true;
    updateText();
    refresh();
  }

  map.on("dragend zoomend", function () {
    if (userMoved) adoptCentre();
  });

  // Only count moves made by the user or by a successful GPS fix, not the initial setView.
  var userMoved = false;
  map.on("dragstart", function () { userMoved = true; });
  map.on("zoomstart", function () { if (hasLocation) userMoved = true; });

  if (startWithSaved) {
    userMoved = true;
    hasLocation = true;
  }

  function updateText() {
    if (!hasLocation) {
      coordsText.textContent = "No location yet";
      accText.textContent = "";
      return;
    }
    coordsText.textContent = latInput.value + ", " + lngInput.value;
    accText.textContent = accInput.value ? "±" + accInput.value + " m" : "";
  }

  /* ---- GPS ---- */
  locateBtn.addEventListener("click", function () {
    if (!navigator.geolocation) {
      coordsText.textContent = "This device cannot share its location";
      return;
    }
    locateBtn.disabled = true;
    locateLabel.textContent = "Locating…";
    navigator.geolocation.getCurrentPosition(function (pos) {
      locateBtn.disabled = false;
      locateLabel.textContent = "Use my location";
      userMoved = true;
      accInput.value = Math.round(pos.coords.accuracy);
      map.setView([pos.coords.latitude, pos.coords.longitude],
        pos.coords.accuracy < 300 ? 18 : 16);
      adoptCentre();
    }, function () {
      locateBtn.disabled = false;
      locateLabel.textContent = "Use my location";
      coordsText.textContent = "Location was not shared. Drag the map under the pin.";
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  });

  /* ---- Submit gating ---- */
  function refresh() {
    var hasNotes = !!(form.elements.notes && form.elements.notes.value.trim());
    submitBtn.disabled = !((hasPhoto || hasNotes) && hasLocation);
    if (!hasPhoto && !hasNotes && !hasLocation) submitLabel.textContent = "Add a photo or a description, and a location";
    else if (!hasPhoto && !hasNotes) submitLabel.textContent = "Add a photo or describe the problem";
    else if (!hasLocation) submitLabel.textContent = "Set the location to send";
    else submitLabel.textContent = "Send report";
  }

  if (form.elements.notes) form.elements.notes.addEventListener("input", refresh);

  form.addEventListener("submit", function () {
    submitBtn.disabled = true;
    submitLabel.textContent = "Sending…";
  });

  updateText();
  refresh();
})();
