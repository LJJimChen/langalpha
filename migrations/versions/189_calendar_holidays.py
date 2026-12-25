"""Persist verified exchange holidays fetched for years after package data.

A yearly sync fetches the next schedule from the exchange and stores it here,
so every worker and every restart sees the same verified dates. Rollback
drops only this cache; the bundled static holidays remain in code.
"""

from alembic import op

revision = "189"
down_revision = "188"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS market_calendar_holidays (
            calendar_id VARCHAR(16) NOT NULL,
            year INTEGER NOT NULL,
            holiday_dates TEXT[] NOT NULL,
            source TEXT NOT NULL,
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (calendar_id, year)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS market_calendar_holidays")
