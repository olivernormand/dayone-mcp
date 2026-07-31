"""Tests for text extraction and date conversion helpers."""

import json
from datetime import datetime

import pytest

from dayone_mcp.db.dayone import DayOneDB, DayOneDBError, _like_escape
from dayone_mcp.utils import CORE_DATA_EPOCH, core_data_to_datetime, extract_text_content




class TestExtractTextContent:
    def test_prefers_markdown(self):
        assert extract_text_content('{"text": "from json"}', "from markdown") == "from markdown"

    def test_falls_back_to_json_when_markdown_blank(self):
        assert extract_text_content('{"text": "from json"}', "   ") == "from json"

    def test_handles_missing_both(self):
        assert extract_text_content(None, None) == ""

    @pytest.mark.parametrize(
        "payload,expected",
        [
            ({"text": "direct"}, "direct"),
            ({"attributedString": {"string": "attributed"}}, "attributed"),
            ({"ops": [{"insert": "quill "}, {"insert": "delta"}]}, "quill delta"),
            ({"delta": {"ops": [{"insert": "nested delta"}]}}, "nested delta"),
            ({"contents": [{"text": "a "}, {"text": "b"}]}, "a b"),
            ({"NSString": "ns string"}, "ns string"),
        ],
    )
    def test_rich_text_formats(self, payload, expected):
        assert extract_text_content(json.dumps(payload), None) == expected

    def test_plain_string_json(self):
        assert extract_text_content('"just a string"', None) == "just a string"

    def test_malformed_json_does_not_raise(self):
        assert isinstance(extract_text_content("{not json at all", None), str)

class TestCoreDataDates:
    def test_epoch_is_2001(self):
        assert core_data_to_datetime(0) == datetime.fromtimestamp(CORE_DATA_EPOCH)

    def test_none_passes_through(self):
        assert core_data_to_datetime(None) is None

    def test_round_trip(self):
        dt = core_data_to_datetime(700_000_000.0)
        assert dt.timestamp() - CORE_DATA_EPOCH == pytest.approx(700_000_000.0)

class TestLikeEscape:
    @pytest.mark.parametrize(
        "raw,expected",
        [("100%", r"100\%"), ("a_b", r"a\_b"), (r"back\slash", r"back\\slash"), ("plain", "plain")],
    )
    def test_wildcards_escaped(self, raw, expected):
        assert _like_escape(raw) == expected

class TestParseMonthDay:
    @pytest.mark.parametrize(
        "value,expected",
        [("07-31", (7, 31)), ("2024-07-31", (7, 31)), ("1-5", (1, 5))],
    )
    def test_valid_formats(self, value, expected):
        assert DayOneDB._parse_month_day(value) == expected

    def test_defaults_to_today(self):
        today = datetime.now()
        assert DayOneDB._parse_month_day(None) == (today.month, today.day)

    @pytest.mark.parametrize("value", ["nonsense", "13-01", "01-45", "2024", "a-b", "1-2-3-4"])
    def test_invalid_rejected(self, value):
        with pytest.raises(DayOneDBError):
            DayOneDB._parse_month_day(value)
