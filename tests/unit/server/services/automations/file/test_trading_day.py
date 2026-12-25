"""Trading-day automations through the automations folder files."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.unit.server.services.automations.file._support import (
    BRIEF,
    CREATED,
    NEW_PATH,
    _create,
    _refusal,
    _row,
    _shown,
    _write,
)

pytestmark = pytest.mark.pack("finance")

CONFIG = {"calendar": "XNYS", "period": "month", "ordinal": -1, "time": "16:00"}


def test_a_trading_day_file_shows_its_config_and_next_run():
    row = _row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=datetime(2030, 10, 1, 13, 0, tzinfo=UTC),
    )

    entry = _shown(row)

    assert entry["trigger_type"] == "trading_day"
    assert entry["trigger_config"] == CONFIG
    assert "cron_expression" not in entry
    assert entry["state"]["next_run_at"] == "2030-10-01T09:00:00-04:00"


def test_a_price_file_does_not_show_a_next_run_slot():
    row = _row(
        trigger_type="price",
        cron_expression=None,
        next_run_at=None,
        trigger_config={"symbol": "AAPL", "conditions": [{"type": "price_below", "value": 200}]},
    )

    assert "next_run_at" not in _shown(row)["state"]


@pytest.mark.asyncio
async def test_a_new_trading_day_file_is_saved_with_its_next_run(db, backend):
    await _create(
        backend,
        {
            "name": "Month-end close",
            "instruction": "Summarize the month.",
            "trigger_type": "trading_day",
            "trigger_config": CONFIG,
            "timezone": "America/New_York",
        },
    )

    row = db.rows[CREATED]
    assert row["trigger_type"] == "trading_day"
    assert row["trigger_config"] == CONFIG
    assert row["next_run_at"] is not None


@pytest.mark.asyncio
async def test_a_new_trading_day_file_with_invalid_config_is_refused_at_trigger_config(db, backend):
    entry = {
        "name": "Bad",
        "instruction": "Go.",
        "trigger_type": "trading_day",
        "trigger_config": {**CONFIG, "ordinal": 0},
    }

    error = await _refusal(backend, db, entry, path=NEW_PATH)

    assert any(field == "trigger_config" for field, _ in error.problems)


@pytest.mark.asyncio
async def test_an_edit_to_a_trading_day_trigger_reschedules_the_file(db, backend):
    row = _row(
        trigger_type="trading_day",
        cron_expression=None,
        trigger_config=CONFIG,
        next_run_at=datetime(2030, 10, 1, 13, 0, tzinfo=UTC),
    )
    db.add(row)
    changed = {**_shown(row), "trigger_config": {**CONFIG, "ordinal": 1}}

    await _write(backend, changed)

    updated = db.rows[BRIEF]
    assert updated["trigger_config"] == {**CONFIG, "ordinal": 1}
    assert updated["next_run_at"] is not None
