import io
import os

import pytest
from PIL import Image


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUUTE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://rooute.example")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-password-123")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "")
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "")
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="https://rooute.example") as c:
        yield c


def make_jpeg(size=(64, 48), exif_gps=True) -> bytes:
    img = Image.new("RGB", size, (120, 120, 120))
    buf = io.BytesIO()
    kwargs = {}
    if exif_gps:
        exif = Image.Exif()
        exif[0x8825] = {1: "N", 2: (50.0, 5.0, 0.0)}  # GPS IFD
        kwargs["exif"] = exif.tobytes()
    img.save(buf, "JPEG", **kwargs)
    return buf.getvalue()
