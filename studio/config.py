import os
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
from decimal import Decimal

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    database: str
    data: Path
    token: str
    signing: str
    mode: str
    daily: Decimal
    monthly: Decimal
    bucket: str
    s3_endpoint: str | None


@lru_cache
def settings() -> Settings:
    data = Path(os.getenv("STUDIO_DATA", ".studio")).resolve()
    data.mkdir(parents=True, exist_ok=True)
    return Settings(
        os.getenv("DATABASE_URL", f"sqlite:///{data}/studio.db"),
        data,
        os.getenv("STUDIO_TOKEN", ""),
        os.getenv("STUDIO_SIGNING_KEY", ""),
        os.getenv("WORKFLOW_MODE", "local"),
        Decimal(os.getenv("DAILY_LIMIT_USD", "5")),
        Decimal(os.getenv("MONTHLY_LIMIT_USD", "50")),
        os.getenv("STORAGE_BUCKET", ""),
        os.getenv("S3_ENDPOINT") or None,
    )
