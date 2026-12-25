"""Market calendar holiday refresh (exchange schedules published each year)."""

from __future__ import annotations

from src.packs import Pack, ServerPart
from src.server.builtin._singleton import singleton

PACK = Pack(
    name="server.calendar",
    server=ServerPart(
        services=(
            singleton(
                "CalendarHolidaySyncer",
                "src.server.services.calendar_holidays",
            ),
        ),
    ),
)
