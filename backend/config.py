from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings:
    def __init__(self) -> None:
        self.env: str = os.getenv("AURORA_ENV", "development").lower()
        self.host: str = os.getenv("AURORA_HOST", "127.0.0.1")
        self.port: int = int(os.getenv("AURORA_PORT", "8000"))
        default_db = f"sqlite:///{(DATA_DIR / 'aurora_bank.db').as_posix()}"
        self.database_url: str = os.getenv("DATABASE_URL", default_db)
        self.secret_key: str = os.getenv("AURORA_SECRET_KEY", "aurora-dev-only-ephemeral-secret-change-in-prod")
        self.redis_url: str = os.getenv("REDIS_URL", "")
        self.enable_mock_inbox: bool = os.getenv("ENABLE_MOCK_INBOX", "true").lower() == "true" and self.env != "preview"
        self.enable_business_clock: bool = os.getenv("ENABLE_BUSINESS_CLOCK", "true").lower() == "true" and self.env != "preview"
        self.enable_sandbox_reset: bool = os.getenv("ENABLE_SANDBOX_RESET", "true").lower() == "true" and self.env in {"development", "sandbox", "test"}
        self.sandbox_reset_token: str = os.getenv("SANDBOX_RESET_CONFIRM_TOKEN", "RESET-AURORA-SANDBOX-ONLY")
        self.seed_random_seed: int = int(os.getenv("SEED_RANDOM_SEED", "20261216"))
        self.seed_base_date: str = os.getenv("SEED_BASE_DATE", "2026-12-16")
        self.is_public_preview: bool = self.env == "preview"


settings = Settings()

# Controlled business clock (for dev/test simulation of due dates, maturities, scheduled jobs)
_business_clock_override: datetime | None = None


def now_utc() -> datetime:
    """Return current business UTC timestamp (or overridden dev clock)."""
    if _business_clock_override is not None:
        return _business_clock_override
    return datetime.now(timezone.utc)


def set_business_clock(dt: datetime | None) -> None:
    global _business_clock_override
    if dt is not None and dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    _business_clock_override = dt


def get_business_clock_override() -> datetime | None:
    return _business_clock_override
