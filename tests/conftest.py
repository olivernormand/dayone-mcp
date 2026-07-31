"""Builds a miniature Day One database so the DB layer can be tested for real.

Mirrors the parts of Day One's Core Data schema the server relies on, including
the decoy tag join tables that exist alongside the real one.
"""

import sqlite3
from datetime import datetime

import pytest

from dayone_mcp.utils import CORE_DATA_EPOCH


def core_data_ts(*args) -> float:
    """datetime(...) as a Core Data timestamp."""
    return datetime(*args).timestamp() - CORE_DATA_EPOCH


# Rich text payload containing Day One's internal JSON keys. An entry whose
# markdown does NOT mention these must never surface when searching for them.
RICH_TEXT_NOISE = (
    '{"meta":{"version":1},"contents":[{"attributes":{"embeddedObjects":[]},'
    '"text":"a quiet evening at home"}]}'
)


@pytest.fixture
def dayone_db_path(tmp_path):
    """Create a synthetic DayOne.sqlite and return its path."""
    path = tmp_path / "DayOne.sqlite"
    conn = sqlite3.connect(path)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE ZJOURNAL (
            Z_PK INTEGER PRIMARY KEY, ZNAME TEXT, ZUUIDFORAUXILIARYSYNC TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE ZENTRY (
            Z_PK INTEGER PRIMARY KEY,
            ZUUID TEXT, ZMARKDOWNTEXT TEXT, ZRICHTEXTJSON TEXT,
            ZCREATIONDATE REAL, ZMODIFIEDDATE REAL,
            ZSTARRED INTEGER, ZTIMEZONE BLOB, ZJOURNAL INTEGER,
            ZLOCATION INTEGER, ZWEATHER INTEGER,
            ZGREGORIANYEAR INTEGER, ZGREGORIANMONTH INTEGER, ZGREGORIANDAY INTEGER
        )
    """)
    cur.execute("CREATE TABLE ZTAG (Z_PK INTEGER PRIMARY KEY, ZNAME TEXT)")

    # The real join table, surrounded by decoys that also match 'Z_%TAGS'.
    # Crucially two decoys sort *before* Z_17TAGS alphabetically, so discovery
    # that just takes the first match picks the wrong table and loses all tags:
    #   Z_11EXCLUDETAGS < Z_12TAGS < Z_17TAGS < Z_8EXCLUDETAGS < Z_8TAGS
    # Z_12TAGS has no ENTRIES column; Z_13TAGS has the right shape but no rows.
    cur.execute("CREATE TABLE Z_11EXCLUDETAGS (Z_11EXCLUDEBOOKS INTEGER, Z_64EXCLUDETAGS INTEGER)")
    cur.execute("CREATE TABLE Z_12TAGS (Z_12BOOKS2 INTEGER, Z_64TAGS INTEGER)")
    cur.execute("CREATE TABLE Z_13TAGS (Z_13ENTRIES INTEGER, Z_64TAGS3 INTEGER)")
    cur.execute("CREATE TABLE Z_17TAGS (Z_17ENTRIES INTEGER, Z_64TAGS1 INTEGER)")
    cur.execute("CREATE TABLE Z_8EXCLUDETAGS (Z_8EXCLUDEBOOKS INTEGER, Z_64EXCLUDETAGS INTEGER)")
    cur.execute("CREATE TABLE Z_8TAGS (Z_8BOOKS2 INTEGER, Z_64TAGS INTEGER)")

    cur.executemany(
        "INSERT INTO ZJOURNAL VALUES (?,?,?)",
        [(1, "Personal", "journal-uuid-1"), (2, "Work", "journal-uuid-2")],
    )
    cur.executemany("INSERT INTO ZTAG VALUES (?,?)", [(1, "travel"), (2, "ideas")])

    entries = [
        # (pk, uuid, markdown, richtext, created, modified, starred, journal,
        #  location, weather, g_year, g_month, g_day)
        (
            1, "uuid-plain", "A morning run through the park", None,
            core_data_ts(2024, 6, 15, 9, 0), core_data_ts(2024, 6, 15, 9, 0),
            0, 1, None, None, 2024, 6, 15,
        ),
        # Markdown never says "embeddedObjects"/"contents" - only the rich text
        # scaffolding does. Regression guard for the LIKE-on-JSON bug.
        (
            2, "uuid-noise", "a quiet evening at home", RICH_TEXT_NOISE,
            core_data_ts(2024, 6, 16, 20, 0), core_data_ts(2024, 6, 16, 20, 0),
            1, 1, 5, 7, 2024, 6, 16,
        ),
        # No markdown at all - text must come from the rich text JSON.
        (
            3, "uuid-richonly", None, '{"text": "notes captured on my phone"}',
            core_data_ts(2024, 6, 17, 12, 0), core_data_ts(2024, 6, 17, 12, 0),
            0, 2, None, None, 2024, 6, 17,
        ),
        # Written just after midnight abroad: Day One files it on the 23rd,
        # but the raw timestamp reads as the 24th in most local timezones.
        (
            4, "uuid-midnight", "landed late, wrote this in the hotel", None,
            core_data_ts(2023, 4, 24, 1, 15), core_data_ts(2023, 4, 24, 1, 15),
            0, 1, None, None, 2023, 4, 23,
        ),
        # Same calendar day, previous year - for "on this day".
        (
            5, "uuid-yearbefore", "same date, a year earlier", None,
            core_data_ts(2022, 4, 23, 14, 0), core_data_ts(2022, 4, 23, 14, 0),
            0, 1, None, None, 2022, 4, 23,
        ),
        # Literal percent sign, to prove LIKE wildcards are escaped.
        (
            6, "uuid-percent", "battery at 100% after the hike", None,
            core_data_ts(2024, 7, 1, 8, 0), core_data_ts(2024, 7, 1, 8, 0),
            0, 1, None, None, 2024, 7, 1,
        ),
        (
            7, "uuid-leap", "leap day entry", None,
            core_data_ts(2024, 2, 29, 10, 0), core_data_ts(2024, 2, 29, 10, 0),
            0, 1, None, None, 2024, 2, 29,
        ),
        # Day One markdown escapes punctuation, so backslashes are everywhere.
        # An unescaped backslash reaching LIKE ... ESCAPE '\' swallows the next
        # character and silently drops the row before Python ever sees it.
        (
            8, "uuid-backslash", r"Florida Day 3 \- Universal Epic", None,
            core_data_ts(2024, 8, 2, 11, 0), core_data_ts(2024, 8, 2, 11, 0),
            0, 1, None, None, 2024, 8, 2,
        ),
    ]
    cur.executemany(
        "INSERT INTO ZENTRY VALUES (?,?,?,?,?,?,?,NULL,?,?,?,?,?,?)", entries
    )

    # uuid-plain -> travel, uuid-midnight -> travel + ideas
    cur.executemany("INSERT INTO Z_17TAGS VALUES (?,?)", [(1, 1), (4, 1), (4, 2)])

    conn.commit()
    conn.close()
    return path


@pytest.fixture
def db(dayone_db_path):
    from dayone_mcp.db import DayOneDB

    return DayOneDB(dayone_db_path)
