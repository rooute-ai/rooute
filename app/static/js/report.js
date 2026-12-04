/* Citizen report form. Location comes from, in order of preference:
 *   1. the photo's own GPS tags (where the photo was taken), read in the browser,
 *   2. the phone's location, requested automatically when the page opens,
 *   3. the map, where the citizen moves the pin by hand (only when 1 and 2 are unavailable).
 * The map is locked by default so that it cannot be moved by accident. "Move pin" unlocks it,
 * and the position only changes when the citizen taps "Done". */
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
  var adjustBtn = document.getElementById("adjust-btn");
  var adjustLabel = document.getElementById("adjust-label");
  var mapEl = document.getElementById("map");
  var photoInput = document.getElementById("photo-input");
  var photoPreview = document.getElementById("photo-preview");
  var photoDrop = document.getElementById("photo-drop");
  var notesInput = document.getElementById("notes");
  var micBtn = document.getElementById("mic-btn");
  var micLabel = document.getElementById("mic-label");

  var SOURCE_LABELS = {
    exif: "From the photo",
    gps: "From your phone",
    manual: "Set by you"
  };

  var hasPhoto = false;
  var source = null;        // "exif" | "gps" | "manual" | null (no location yet)
  var adjusting = false;    // true between "Move pin" and "Done"
  var programmatic = false; // true while the code itself moves the map

  /* ---- Map ---- */
  var startWithSaved = latInput.value && lngInput.value;
  if (startWithSaved) source = "manual";

  var map = L.map("map", { zoomControl: true, attributionControl: true, dragging: false,
    touchZoom: false, scrollWheelZoom: false, doubleClickZoom: false, boxZoom: false, keyboard: false })
    .setView(
      startWithSaved ? [parseFloat(latInput.value), parseFloat(lngInput.value)] : [20, 0],
      startWithSaved ? 17 : 2,
      { animate: false }
    );
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);

  function setMapInteractive(on) {
    var handlers = [map.dragging, map.touchZoom, map.scrollWheelZoom, map.doubleClickZoom, map.boxZoom, map.keyboard];
    handlers.forEach(function (h) { if (on) h.enable(); else h.disable(); });
    mapEl.classList.toggle("is-adjusting", on);
  }

  // The centre under the pin is the location; it is written to the form only when set.
  function writeCentre() {
    var c = map.getCenter();
    latInput.value = c.lat.toFixed(6);
    lngInput.value = c.lng.toFixed(6);
    updateText();
    refresh();
  }

  // Put the pin at a known position (photo, phone or the citizen's own button press).
  function placeAt(lat, lng, zoom, src, accuracy) {
    source = src;
    accInput.value = accuracy ? String(Math.round(accuracy)) : "";
    programmatic = true;
    map.setView([lat, lng], zoom, { animate: false });
    programmatic = false;
    writeCentre();
  }

  function setAdjusting(on) {
    adjusting = on;
    setMapInteractive(on);
    adjustLabel.textContent = on ? "Done" : "Move pin";
    adjustBtn.setAttribute("aria-pressed", on ? "true" : "false");
    if (!on) commitAdjustment();
    updateText();
    refresh();
  }

  // Done: keep the pin where it is. Moving it counts as the citizen's own choice.
  function commitAdjustment() {
    var c = map.getCenter();
    var moved = Math.abs(c.lat - parseFloat(latInput.value)) > 1e-6 ||
                Math.abs(c.lng - parseFloat(lngInput.value)) > 1e-6;
    if (moved || source === null) {
      source = "manual";
      accInput.value = "";
    }
    writeCentre();
  }

  adjustBtn.addEventListener("click", function () { setAdjusting(!adjusting); });

  function updateText() {
    if (adjusting) {
      coordsText.textContent = "Drag the map so the pin sits on the problem";
      accText.textContent = "";
      return;
    }
    if (source === null) {
      coordsText.textContent = "No location yet";
      accText.textContent = "";
      return;
    }
    coordsText.textContent = SOURCE_LABELS[source];
    var parts = [latInput.value + ", " + lngInput.value];
    if (accInput.value) parts.push("±" + accInput.value + " m");
    accText.textContent = parts.join(" · ");
  }

  /* ---- Phone location ---- */
  function setLocateBusy(busy) {
    locateBtn.disabled = busy;
    locateLabel.textContent = busy ? "Locating…" : "Find me";
  }

  // automatic: on page open, and only while no better source has placed the pin.
  // Pressing the button is an explicit request and always places the pin.
  function locate(automatic) {
    if (!navigator.geolocation) {
      if (!automatic) coordsText.textContent = "This device cannot share its location. Move the pin by hand.";
      return;
    }
    if (automatic && source !== null) return;
    setLocateBusy(true);
    navigator.geolocation.getCurrentPosition(function (pos) {
      setLocateBusy(false);
      if (automatic && source !== null) return; // a photo or a manual pin arrived first
      if (adjusting) setAdjusting(false);
      placeAt(pos.coords.latitude, pos.coords.longitude,
        pos.coords.accuracy < 300 ? 18 : 16, "gps", pos.coords.accuracy);
    }, function () {
      setLocateBusy(false);
      if (source === null) {
        coordsText.textContent = "We could not find your location. Use Move pin to place it.";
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
      if (gps && source !== "manual" && !adjusting) placeAt(gps.lat, gps.lng, 18, "exif", null);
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

  /* ---- Dictation (speech to text in the notes) ---- */
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (Recognition && micBtn) {
    micBtn.hidden = false;
    var recognizer = null;
    micBtn.addEventListener("click", function () {
      if (recognizer) { recognizer.stop(); return; }
      recognizer = new Recognition();
      recognizer.lang = navigator.language || "en-US";
      recognizer.continuous = true;
      recognizer.interimResults = false;
      recognizer.onresult = function (event) {
        var said = "";
        for (var i = event.resultIndex; i < event.results.length; i++) {
          if (event.results[i].isFinal) said += event.results[i][0].transcript;
        }
        said = said.trim();
        if (!said) return;
        var joined = notesInput.value ? notesInput.value.replace(/\s+$/, "") + " " + said : said;
        notesInput.value = joined.slice(0, notesInput.maxLength || 1000);
      };
      recognizer.onend = function () { recognizer = null; setMic(false); };
      recognizer.onerror = function () { recognizer = null; setMic(false); micLabel.textContent = "Dictation unavailable"; };
      recognizer.start();
      setMic(true);
    });
  }

  function setMic(listening) {
    micBtn.setAttribute("aria-pressed", listening ? "true" : "false");
    micBtn.classList.toggle("is-listening", listening);
    micLabel.textContent = listening ? "Listening… tap to stop" : "Dictate";
  }

  /* ---- Submit gating ---- */
  // A photo or a written description is enough; the location is always required.
  function refresh() {
    var hasLocation = source !== null;
    var hasNotes = !!(notesInput && notesInput.value.trim());
    submitBtn.disabled = !((hasPhoto || hasNotes) && hasLocation) || adjusting;
    if (!hasPhoto && !hasNotes && !hasLocation) submitLabel.textContent = "Add a photo or a description, and a location";
    else if (!hasPhoto && !hasNotes) submitLabel.textContent = "Add a photo or describe the problem";
    else if (!hasLocation) submitLabel.textContent = "Set the location to send";
    else submitLabel.textContent = "Send report";
  }

  notesInput.addEventListener("input", refresh);

  form.addEventListener("submit", function () {
    submitBtn.disabled = true;
    submitLabel.textContent = "Sending…";
  });

  // Start: a saved location (e.g. after a validation error) is kept; otherwise ask the phone.
  updateText();
  refresh();
  if (startWithSaved) {
    accText.textContent = latInput.value + ", " + lngInput.value;
  } else {
    locate(true);
  }
})();
