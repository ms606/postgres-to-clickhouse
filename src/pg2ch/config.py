"""Settings come from environment variables; the defaults match docker-compose.yml."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    pg_dsn: str = "postgresql://app:app@localhost:5432/shop"
    ch_host: str = "localhost"
    ch_port: int = 8123
    ch_user: str = "app"
    ch_password: str = field(default="app", repr=False)
    ch_database: str = "analytics"
    # ClickHouse prefers a few large inserts over many small ones.
    batch_size: int = 50_000
    # Each run re-reads this many seconds before its bookmark, to catch rows from
    # transactions that committed late. Safe because re-writing a row is harmless.
    lookback_seconds: int = 60

    @classmethod
    def from_env(cls) -> Settings:
        d = cls()
        return cls(
            pg_dsn=os.getenv("PG_DSN", d.pg_dsn),
            ch_host=os.getenv("CH_HOST", d.ch_host),
            ch_port=int(os.getenv("CH_PORT", d.ch_port)),
            ch_user=os.getenv("CH_USER", d.ch_user),
            ch_password=os.getenv("CH_PASSWORD", d.ch_password),
            ch_database=os.getenv("CH_DATABASE", d.ch_database),
            batch_size=int(os.getenv("SYNC_BATCH_SIZE", d.batch_size)),
            lookback_seconds=int(os.getenv("SYNC_LOOKBACK_SECONDS", d.lookback_seconds)),
        )
