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

class TestSearchEntries:
    @pytest.mark.parametrize("term", ["embeddedObjects", "contents", "attributes", "meta"])
    def test_rich_text_json_keys_never_match(self, db, term):
        """The core bug: JSON scaffolding must not be searchable as content."""
        assert db.search_entries(term) == []

    def test_finds_real_markdown_content(self, db):
        results = db.search_entries("morning run")
        assert [e.uuid for e in results] == ["uuid-plain"]

    def test_finds_text_in_rich_text_only_entry(self, db):
        """Entries with no markdown still have searchable extracted text."""
        results = db.search_entries("captured on my phone")
        assert [e.uuid for e in results] == ["uuid-richonly"]

    def test_the_noisy_entry_is_still_findable_by_its_real_text(self, db):
        assert [e.uuid for e in db.search_entries("quiet evening")] == ["uuid-noise"]

    def test_case_insensitive(self, db):
        assert [e.uuid for e in db.search_entries("MORNING RUN")] == ["uuid-plain"]

    def test_percent_is_matched_literally(self, db):
        assert [e.uuid for e in db.search_entries("100%")] == ["uuid-percent"]

    def test_backslash_in_query_still_matches(self, db):
        r"""Day One escapes markdown punctuation, so queries contain backslashes.

        Unescaped, the '\' is eaten by LIKE ... ESCAPE '\' and the row is
        dropped in SQL - a false negative the Python filter cannot recover.
        """
        assert [e.uuid for e in db.search_entries(r"Day 3 \- Universal")] == ["uuid-backslash"]

    def test_wildcards_do_not_broaden_the_match(self, db):
        assert db.search_entries("battery%hike") == []
        assert db.search_entries("battery_at") == []

    def test_journal_filter(self, db):
        assert db.search_entries("notes", journal="Work")
        assert db.search_entries("notes", journal="Personal") == []

    def test_limit_is_respected_and_clamped(self, db):
        assert len(db.search_entries("e", limit=2)) == 2
        assert len(db.search_entries("e", limit=0)) == 1
        assert len(db.search_entries("e", limit=9999)) <= 50

    def test_blank_query_returns_nothing(self, db):
        assert db.search_entries("   ") == []

class TestOnThisDay:
    def test_uses_day_ones_own_date_not_the_timestamp(self, db):
        """Entry written at 01:15 is filed on the 23rd, as Day One recorded it."""
        found = {e.uuid for e in db.get_entries_on_this_day("04-23", years_back=10)}
        assert found == {"uuid-midnight", "uuid-yearbefore"}

    def test_not_returned_under_the_timestamp_derived_date(self, db):
        assert db.get_entries_on_this_day("04-24", years_back=10) == []

    def test_years_back_limits_the_window(self, db):
        found = {e.uuid for e in db.get_entries_on_this_day("2023-04-23", years_back=3)}
        assert found == {"uuid-midnight"}, "2022 entry is outside a 3-year window"

    def test_years_ago_is_computed(self, db):
        entry = db.get_entries_on_this_day("04-23", years_back=10)[0]
        assert entry.year == 2023
        assert entry.years_ago == datetime.now().year - 2023

    def test_leap_day(self, db):
        assert [e.uuid for e in db.get_entries_on_this_day("02-29", years_back=10)] == ["uuid-leap"]

    def test_accepts_both_date_formats(self, db):
        assert db.get_entries_on_this_day("04-23", years_back=10) == db.get_entries_on_this_day(
            "1999-04-23", years_back=10
        )

    @pytest.mark.parametrize("bad", ["nope", "13-01", "01-99", "2024"])
    def test_invalid_dates_rejected(self, db, bad):
        with pytest.raises(DayOneDBError):
            db.get_entries_on_this_day(bad)

class TestGetEntry:
    def test_returns_full_entry(self, db):
        entry = db.get_entry("uuid-noise")
        assert entry.text == "a quiet evening at home"
        assert entry.journal_name == "Personal"
        assert entry.starred is True
        assert entry.has_location and entry.has_weather
        assert entry.year == 2024

    def test_unknown_uuid_returns_none(self, db):
        assert db.get_entry("does-not-exist") is None

class TestJournalsAndCounts:
    def test_list_journals(self, db):
        journals = {j.name: j for j in db.list_journals()}
        assert journals["Personal"].entry_count == 7
        assert journals["Work"].entry_count == 1
        assert journals["Work"].last_entry_date is not None

    def test_entry_counts(self, db):
        assert db.get_entry_count() == 8
        assert db.get_entry_count(journal="Work") == 1
        assert db.get_entry_count(journal="Nonexistent") == 0

    def test_recent_entries_are_newest_first(self, db):
        entries = db.read_recent_entries(limit=3)
        dates = [e.creation_date for e in entries]
        assert dates == sorted(dates, reverse=True)

    def test_recent_entries_limit_clamped(self, db):
        assert len(db.read_recent_entries(limit=0)) == 1
        assert len(db.read_recent_entries(limit=9999)) == 8

class TestIndexKeys:
    def test_keys_cover_every_entry(self, db):
        keys = db.get_entry_index_keys()
        assert len(keys) == 8
        assert all(isinstance(v, float) for v in keys.values())

    def test_fetch_by_uuids(self, db):
        entries = db.get_entries_by_uuids(["uuid-plain", "uuid-leap", "missing"])
        assert {e.uuid for e in entries} == {"uuid-plain", "uuid-leap"}

    def test_fetch_by_uuids_empty(self, db):
        assert db.get_entries_by_uuids([]) == []

class TestEndToEndSync:
    """FTS sync driven by the real DayOneDB, not a stub."""

    def test_index_matches_the_journal(self, db, tmp_path):
        fts = FTSIndex(tmp_path / "fts.sqlite")
        stats = fts.sync(db)

        assert stats.added == 8
        assert stats.total_indexed == 8
        assert fts.sync(db).added == 0

    def test_indexed_content_is_searchable(self, db, tmp_path):
        fts = FTSIndex(tmp_path / "fts.sqlite")
        fts.sync(db)

        assert [r.uuid for r in fts.search('"morning run"')] == ["uuid-plain"]
        # 'travel' appears only as a tag, so the tags column must be indexed
        assert {r.uuid for r in fts.search("travel")} == {"uuid-plain", "uuid-midnight"}

    def test_json_noise_is_not_indexed(self, db, tmp_path):
        fts = FTSIndex(tmp_path / "fts.sqlite")
        fts.sync(db)
        assert fts.search("embeddedObjects") == []

    def test_year_filter_uses_day_ones_calendar_year(self, db, tmp_path):
        fts = FTSIndex(tmp_path / "fts.sqlite")
        fts.sync(db)
        assert [r.uuid for r in fts.search("hotel", year=2023)] == ["uuid-midnight"]
        assert fts.search("hotel", year=2024) == []

class TestConfiguration:
    def test_env_var_selects_database(self, dayone_db_path, monkeypatch):
        monkeypatch.setenv("DAYONE_DB_PATH", str(dayone_db_path))
        assert DayOneDB().get_entry_count() == 8

    def test_missing_database_is_a_clear_error(self, tmp_path):
        with pytest.raises(DayOneDBError, match="not found"):
            DayOneDB(tmp_path / "nope.sqlite")
