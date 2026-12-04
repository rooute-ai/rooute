"""The browser-side EXIF reader (app/static/js/exif.js) must read GPS tags from real JPEGs."""

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

NODE = shutil.which("node")
EXIF_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "exif.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def jpeg(gps=None) -> bytes:
    buf = io.BytesIO()
    kwargs = {}
    if gps is not None:
        exif = Image.Exif()
        exif[0x8825] = gps  # GPS IFD
        kwargs["exif"] = exif.tobytes()
    Image.new("RGB", (8, 8), (120, 120, 120)).save(buf, "JPEG", **kwargs)
    return buf.getvalue()


def read_in_browser_reader(tmp_path: Path, files: dict[str, bytes]) -> dict:
    paths = {}
    for name, data in files.items():
        path = tmp_path / f"{name}.jpg"
        path.write_bytes(data)
        paths[name] = str(path)
    script = tmp_path / "read_exif.js"
    script.write_text(
        "const fs = require('fs');\n"
        f"const {{ readGps }} = require({json.dumps(str(EXIF_JS))});\n"
        f"const files = {json.dumps(paths)};\n"
        "const out = {};\n"
        "for (const [name, p] of Object.entries(files)) {\n"
        "  const b = fs.readFileSync(p);\n"
        "  out[name] = readGps(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));\n"
        "}\n"
        "console.log(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    result = subprocess.run([NODE, str(script)], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(result.stdout)


def test_reads_north_east_position(tmp_path):
    data = jpeg({1: "N", 2: (50.0, 5.0, 0.0), 3: "E", 4: (14.0, 25.0, 0.0)})
    got = read_in_browser_reader(tmp_path, {"gps_photo": data})["gps_photo"]
    assert got["lat"] == pytest.approx(50.083333, abs=1e-5)
    assert got["lng"] == pytest.approx(14.416667, abs=1e-5)


def test_south_and_west_are_negative(tmp_path):
    data = jpeg({1: "S", 2: (33.0, 52.0, 0.0), 3: "W", 4: (70.0, 39.0, 0.0)})
    got = read_in_browser_reader(tmp_path, {"south": data})["south"]
    assert got["lat"] == pytest.approx(-33.866667, abs=1e-5)
    assert got["lng"] == pytest.approx(-70.65, abs=1e-5)


def test_photo_without_gps_returns_null(tmp_path):
    got = read_in_browser_reader(tmp_path, {"plain": jpeg(), "no_gps_tag": jpeg({1: "N"})})
    assert got == {"plain": None, "no_gps_tag": None}


def test_non_jpeg_returns_null(tmp_path):
    got = read_in_browser_reader(tmp_path, {"text": b"not an image at all"})
    assert got == {"text": None}
