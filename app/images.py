"""Validate and normalise uploaded photos. Re-encoding strips EXIF (including GPS)."""

from __future__ import annotations

import io
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_SIDE = 2000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

# iPhones often send HEIC. Enabled when pillow-heif loads; the container always has it.
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    ALLOWED_FORMATS.add("HEIF")
    HEIC_AVAILABLE = True
except Exception:  # missing wheel or native library blocked on this machine
    HEIC_AVAILABLE = False


class InvalidImage(ValueError):
    pass


def save_report_image(raw: bytes, images_dir: Path) -> str:
    """Validate the bytes, re-encode as JPEG without metadata, return the stored file name."""
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in ALLOWED_FORMATS:
                raise InvalidImage("Please upload a JPEG, PNG, WebP or HEIC photo." if HEIC_AVAILABLE else "Please upload a JPEG, PNG or WebP photo.")
            probe.verify()
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)  # honour rotation before dropping metadata
            img = img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            name = f"{uuid.uuid4().hex}.jpg"
            images_dir.mkdir(parents=True, exist_ok=True)
            img.save(images_dir / name, "JPEG", quality=85, optimize=True)
            return name
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise InvalidImage("That file does not look like a photo.") from exc
