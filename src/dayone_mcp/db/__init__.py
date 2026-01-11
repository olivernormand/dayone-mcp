"""Database access layer for Day One."""

from .dayone import DayOneDB, DayOneDBError
from .fts import FTSIndex, FTSError, SearchResult, SyncStats, IndexStats

__all__ = [
    "DayOneDB",
    "DayOneDBError",
    "FTSIndex",
    "FTSError",
    "SearchResult",
    "SyncStats",
    "IndexStats",
]
