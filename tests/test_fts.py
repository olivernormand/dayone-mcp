"""Tests for the FTS index, focused on sync reconciliation."""

from datetime import datetime

import pytest

from dayone_mcp.db import FTSIndex
from dayone_mcp.db.dayone import Entry


class FakeDayOneDB:
    """Stands in for DayOneDB: {uuid: (modified_date, text)}."""

    def __init__(self, entries: dict[str, tuple[float, str]]):
        self.entries = entries

    def get_entry_index_keys(self) -> dict[str, float]:
        return {uuid: modified for uuid, (modified, _) in self.entries.items()}

    def get_entries_by_uuids(self, uuids: list[str]) -> list[Entry]:
        return [
            Entry(
                uuid=uuid,
                text=self.entries[uuid][1],
                creation_date=datetime(2024, 6, 1),
                modified_date=datetime(2024, 6, 1),
                journal_name="Personal",
                tags=["alpha"],
                starred=False,
                has_location=False,
                has_weather=False,
                timezone=None,
                year=2024,
            )
            for uuid in uuids
            if uuid in self.entries
        ]


@pytest.fixture
def fts(tmp_path):
    return FTSIndex(tmp_path / "fts.sqlite")


@pytest.fixture
def db():
    return FakeDayOneDB({"a": (100.0, "alpha text"), "b": (100.0, "bravo text")})


def test_initial_sync_indexes_everything(fts, db):
    stats = fts.sync(db)
    assert (stats.added, stats.updated, stats.deleted) == (2, 0, 0)
    assert stats.total_indexed == 2


def test_repeat_sync_is_a_noop(fts, db):
    fts.sync(db)
    stats = fts.sync(db)
    assert (stats.added, stats.updated, stats.deleted) == (0, 0, 0)


def test_deleted_entry_is_removed_from_index(fts, db):
    fts.sync(db)
    del db.entries["b"]

    stats = fts.sync(db)

    assert stats.deleted == 1
    assert stats.total_indexed == 1
    assert fts.search("bravo") == []


def test_backdated_edit_is_reindexed(fts, db):
    """An entry edited on another device syncs with an older modified date.

    A watermark-based sync would skip it forever; reconciliation catches it.
    """
    fts.sync(db)
    db.entries["a"] = (50.0, "alpha rewritten offline")

    stats = fts.sync(db)

    assert stats.updated == 1
    assert len(fts.search("rewritten")) == 1

    # exactly one row for that uuid, holding the new text - no stale duplicate
    rows = [r for r in fts.search("alpha", limit=50) if r.uuid == "a"]
    assert len(rows) == 1
    assert rows[0].text == "alpha rewritten offline"
    assert stats.total_indexed == 2


def test_new_entry_with_old_timestamp_is_added(fts, db):
    fts.sync(db)
    db.entries["c"] = (1.0, "charlie text")

    stats = fts.sync(db)

    assert stats.added == 1
    assert len(fts.search("charlie")) == 1


def test_full_rebuild_clears_stale_rows(fts, db):
    fts.sync(db)
    del db.entries["b"]

    stats = fts.sync(db, full_rebuild=True)

    assert stats.added == 1
    assert stats.total_indexed == 1
    assert fts.search("bravo") == []


def test_search_limit_is_clamped(fts):
    many = FakeDayOneDB({f"u{i}": (1.0, "common word") for i in range(80)})
    fts.sync(many)

    assert len(fts.search("common", limit=5000)) == 50
    assert len(fts.search("common", limit=0)) == 1


def test_search_filters(fts, db):
    fts.sync(db)
    assert len(fts.search("text", journal="Personal")) == 2
    assert fts.search("text", journal="Work") == []
    assert len(fts.search("text", year=2024)) == 2
    assert fts.search("text", year=1999) == []
    assert fts.search("text", starred_only=True) == []


def test_stats_reflect_sync(fts, db):
    fts.sync(db)
    stats = fts.get_stats()
    assert stats.indexed_entries == 2
    assert stats.last_sync is not None
    assert stats.fts_db_size_bytes > 0
