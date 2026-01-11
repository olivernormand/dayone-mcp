"""Date conversion utilities for Day One Core Data timestamps."""

from datetime import datetime
from typing import Optional

# Core Data epoch: 2001-01-01 00:00:00 UTC as Unix timestamp
CORE_DATA_EPOCH = 978307200


def core_data_to_datetime(core_data_ts: Optional[float]) -> Optional[datetime]:
    """Convert Core Data timestamp to Python datetime.

    Core Data stores timestamps as seconds since 2001-01-01 00:00:00 UTC.

    Args:
        core_data_ts: Core Data timestamp (seconds since 2001-01-01)

    Returns:
        Python datetime object, or None if input is None
    """
    if core_data_ts is None:
        return None
    return datetime.fromtimestamp(core_data_ts + CORE_DATA_EPOCH)


def datetime_to_core_data(dt: Optional[datetime]) -> Optional[float]:
    """Convert Python datetime to Core Data timestamp.

    Args:
        dt: Python datetime object

    Returns:
        Core Data timestamp, or None if input is None
    """
    if dt is None:
        return None
    return dt.timestamp() - CORE_DATA_EPOCH
