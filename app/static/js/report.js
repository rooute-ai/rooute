/* Citizen report form. Location comes from, in order of preference:
 *   1. the photo's own GPS tags (where the photo was taken), read in the browser,
 *   2. the phone's location, requested automatically when the page opens,
 *   3. the map, where the citizen places the pin by hand (only when 1 and 2 are unavailable).
 * A position the citizen sets by hand always wins over automatic sources. */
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

  var SOURCE_LABELS = {
    exif: "From the photo",
    gps: "From your phone",
    manual: "Set by you"
  };

  var hasPhoto = false;
  var source = null;           // "exif" | "gps" | "manual" | null (no location yet)
  var programmatic = false;    // true while the code itself moves the map

  /* ---- Map: the report location is the centre under the fixed pin ---- */
  var startWithSaved = latInput.value && lngInput.value;
  if (startWithSaved) source = "manual";

  var map = L.map("map", { zoomControl: true, attributionControl: true })
    .setView(
      startWithSaved ? [parseFloat(latInput.value), parseFloat(lngInput.value)] : [20, 0],
      startWithSaved ? 17 : 2
    );
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);

  // The centre under the pin is the location. Any move the code did not make is the citizen's own.
  function writeCentre() {
    var c = map.getCenter();
    latInput.value = c.lat.toFixed(6);
    lngInput.value = c.lng.toFixed(6);
    updateText();
    refresh();
  }

  map.on("moveend", function () {
    if (programmatic) return;
    source = "manual";
    accInput.value = "";
    writeCentre();
  });

  // Put the pin at a known position (photo, phone or the citizen's own button press).
  function placeAt(lat, lng, zoom, src, accuracy) {
    source = src;
    accInput.value = accuracy ? String(Math.round(accuracy)) : "";
    programmatic = true;
    map.setView([lat, lng], zoom, { animate: false });
    programmatic = false;
    writeCentre();
  }

  function updateText() {
    if (source === null) {
      coordsText.textContent = "No location yet";
      accText.textContent = "";
      return;
    }
    coordsText.textContent = latInput.value + ", " + lngInput.value;
    var parts = [SOURCE_LABELS[source]];
    if (accInput.value) parts.push("±" + accInput.value + " m");
    accText.textContent = parts.join(" · ");
  }

  /* ---- Phone location ---- */
  function setLocateBusy(busy) {
    locateBtn.disabled = busy;
    locateLabel.textContent = busy ? "Locating…" : "Use my location";
  }

  // automatic: on page open, and only while no better source has placed the pin.
  // Pressing the button is an explicit request and always places the pin.
  function locate(automatic) {
    if (!navigator.geolocation) {
      if (!automatic) coordsText.textContent = "This device cannot share its location. Drag the map under the pin.";
      return;
    }
    if (automatic && source !== null) return;
    setLocateBusy(true);
    navigator.geolocation.getCurrentPosition(function (pos) {
      setLocateBusy(false);
      if (automatic && source !== null) return; // a photo or a manual pin arrived first
      placeAt(pos.coords.latitude, pos.coords.longitude,
        pos.coords.accuracy < 300 ? 18 : 16, "gps", pos.coords.accuracy);
    }, function () {
      setLocateBusy(false);
      if (source === null) {
        coordsText.textContent = "We could not find your location. Drag the map under the pin.";
      }
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  }

  locateBtn.addEventListener("click", function () { locate(false); });

  /* ---- Photo location (EXIF GPS), read in the browser so nothing is uploaded first ---- */
  function readPhotoLocation(file) {
    if (!file || !file.arrayBuffer || !window.RouuteExif) return;
    file.arrayBuffer().then(function (buffer) {
      var gps = window.RouuteExif.readGps(buffer);
      // The photo's position beats the phone's, but never overrides a pin the citizen set.
      if (gps && source !== "manual") placeAt(gps.lat, gps.lng, 18, "exif", null);
    }).catch(function () { /* unreadable photo: fall back to the phone or the map */ });
  }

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
      readPhotoLocation(file);
    }
    refresh();
  });

  /* ---- Submit gating ---- */
  function refresh() {
    var hasLocation = source !== null;
    submitBtn.disabled = !(hasPhoto && hasLocation);
    if (!hasPhoto && !hasLocation) submitLabel.textContent = "Add a photo and a location to send";
    else if (!hasPhoto) submitLabel.textContent = "Add a photo to send";
    else if (!hasLocation) submitLabel.textContent = "Set the location to send";
    else submitLabel.textContent = "Send report";
  }

  form.addEventListener("submit", function () {
    submitBtn.disabled = true;
    submitLabel.textContent = "Sending…";
  });

  // Start: a saved location (e.g. after a validation error) is kept; otherwise ask the phone.
  updateText();
  refresh();
  if (startWithSaved) {
    accText.textContent = SOURCE_LABELS.manual;
  } else {
    locate(true);
  }
})();
