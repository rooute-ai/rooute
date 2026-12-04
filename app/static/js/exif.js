/* Reads the GPS position from a JPEG's EXIF block, without loading the whole image.
 * Returns {lat, lng} or null (no EXIF, no GPS tags, not a JPEG, or malformed data). */
(function (root) {
  "use strict";

  function ascii(view, offset, length) {
    var s = "";
    for (var i = 0; i < length && offset + i < view.byteLength; i++) {
      s += String.fromCharCode(view.getUint8(offset + i));
    }
    return s;
  }

  // Three rationals (degrees, minutes, seconds) to a decimal degree, signed by the reference letter.
  function dms(view, base, offset, le, ref) {
    var parts = [];
    for (var i = 0; i < 3; i++) {
      var num = view.getUint32(base + offset + i * 8, le);
      var den = view.getUint32(base + offset + i * 8 + 4, le);
      parts.push(den ? num / den : 0);
    }
    var value = parts[0] + parts[1] / 60 + parts[2] / 3600;
    return ref === "S" || ref === "W" ? -value : value;
  }

  function readIfd(view, base, ifdOffset, le) {
    var tags = {};
    var count = view.getUint16(base + ifdOffset, le);
    for (var i = 0; i < count; i++) {
      var entry = base + ifdOffset + 2 + i * 12;
      tags[view.getUint16(entry, le)] = {
        type: view.getUint16(entry + 2, le),
        count: view.getUint32(entry + 4, le),
        valueOffset: view.getUint32(entry + 8, le),
        entry: entry
      };
    }
    return tags;
  }

  function parseTiff(view, base) {
    var order = view.getUint16(base, false);
    if (order !== 0x4949 && order !== 0x4d4d) return null;  // "II" little endian or "MM" big endian
    var le = order === 0x4949;
    if (view.getUint16(base + 2, le) !== 42) return null;

    var ifd0 = readIfd(view, base, view.getUint32(base + 4, le), le);
    if (!ifd0[0x8825]) return null;
    var gpsPointer = ifd0[0x8825].valueOffset;
    var gps = readIfd(view, base, gpsPointer, le);
    if (!gps[2] || !gps[4]) return null;

    // Latitude/longitude refs are single ASCII letters stored inline in the entry.
    var latRef = gps[1] ? ascii(view, gps[1].entry + 8, 1) : "N";
    var lngRef = gps[3] ? ascii(view, gps[3].entry + 8, 1) : "E";
    var lat = dms(view, base, gps[2].valueOffset, le, latRef);
    var lng = dms(view, base, gps[4].valueOffset, le, lngRef);
    if (!isFinite(lat) || !isFinite(lng)) return null;
    if (Math.abs(lat) > 90 || Math.abs(lng) > 180) return null;
    if (lat === 0 && lng === 0) return null;
    return { lat: lat, lng: lng };
  }

  function readGps(buffer) {
    try {
      var view = new DataView(buffer);
      if (view.byteLength < 4 || view.getUint16(0, false) !== 0xffd8) return null;
      var offset = 2;
      while (offset + 4 <= view.byteLength) {
        if (view.getUint8(offset) !== 0xff) return null;
        var marker = view.getUint8(offset + 1);
        if (marker === 0xda) return null; // start of scan: no more metadata segments
        var length = view.getUint16(offset + 2, false);
        if (marker === 0xe1 && ascii(view, offset + 4, 4) === "Exif") {
          return parseTiff(view, offset + 10);
        }
        offset += 2 + length;
      }
      return null;
    } catch (err) {
      return null;
    }
  }

  root.RouuteExif = { readGps: readGps };
  if (typeof module !== "undefined") module.exports = { readGps: readGps };
})(typeof window !== "undefined" ? window : globalThis);
