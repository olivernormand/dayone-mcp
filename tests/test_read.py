"""Tests for the Day One database read layer, against a synthetic database."""

from datetime import datetime

import pytest

from dayone_mcp.db import DayOneDB, DayOneDBError, FTSIndex


class TestTagDiscovery:
    def test_picks_the_real_join_table_over_decoys(self, db):
        assert db._tag_join_table == "Z_17TAGS"
        assert db._tag_entry_column == "Z_17ENTRIES"
        assert db._tag_tag_column == "Z_64TAGS1"

    def test_tags_are_attached_to_entries(self, db):
        tags = {e.uuid: e.tags for e in db.read_recent_entries(limit=50)}
        assert tags["uuid-plain"] == ["travel"]
        assert sorted(tags["uuid-midnight"]) == ["ideas", "travel"]
        assert tags["uuid-richonly"] == []
