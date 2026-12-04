"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    public_base_url: str
    municipality_name: str
    turnstile_site_key: str
    turnstile_secret_key: str
    admin_password: str  # empty means: generate on first start
    seed_dir: Path = Path(__file__).resolve().parents[1] / "seed"
    max_upload_bytes: int = 15 * 1024 * 1024
    max_location_accuracy_m: float = 150.0

    @property
    def db_path(self) -> Path:
        return self.data_dir / "rooute.sqlite3"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("ROUUTE_DATA_DIR", "./data")).resolve()
    return Settings(
        data_dir=data_dir,
        public_base_url=os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/"),
        municipality_name=os.environ.get("MUNICIPALITY_NAME", "My Municipality"),
        turnstile_site_key=os.environ.get("TURNSTILE_SITE_KEY", ""),
        turnstile_secret_key=os.environ.get("TURNSTILE_SECRET_KEY", ""),
        admin_password=os.environ.get("ADMIN_PASSWORD", ""),
        seed_dir=Path(os.environ.get("ROUUTE_SEED_DIR", str(Path(__file__).resolve().parents[1] / "seed"))),
    )
