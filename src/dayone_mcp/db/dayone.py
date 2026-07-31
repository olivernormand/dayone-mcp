"""Day One database access layer.

Provides read-only access to the Day One SQLite database.
"""

import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

from ..utils import core_data_to_datetime, extract_text_content


class DayOneDBError(Exception):
    """Exception raised for Day One database errors."""

    pass


@dataclass
class Entry:
    """Represents a Day One journal entry."""

    uuid: str
    text: str
    creation_date: Optional[datetime]
    modified_date: Optional[datetime]
    journal_name: str
    tags: list[str]
    starred: bool
    has_location: bool
    has_weather: bool
    timezone: Optional[str]
    year: Optional[int] = None
    years_ago: Optional[int] = None


@dataclass
class Journal:
    """Represents a Day One journal."""

    name: str
    uuid: str
    entry_count: int
    last_entry_date: Optional[datetime]


# Shared column list for entry queries.
#
# ZGREGORIAN* are Day One's own record of which calendar day an entry belongs to,
# in the timezone the entry was written in. Deriving the date from ZCREATIONDATE
# instead would use the *reading* machine's timezone, which misfiles entries
# written near midnight or while travelling.
_ENTRY_COLUMNS = """
    e.ZUUID as uuid,
    e.ZRICHTEXTJSON as rich_text,
    e.ZMARKDOWNTEXT as markdown_text,
    e.ZCREATIONDATE as creation_date,
    e.ZMODIFIEDDATE as modified_date,
    e.ZSTARRED as starred,
    e.ZTIMEZONE as timezone,
    j.ZNAME as journal_name,
    e.ZLOCATION as location,
    e.ZWEATHER as weather,
    e.ZGREGORIANYEAR as gregorian_year
"""

_ENTRY_FROM = "FROM ZENTRY e LEFT JOIN ZJOURNAL j ON e.ZJOURNAL = j.Z_PK"

# Max host parameters per statement, kept well below SQLite's limit.
_UUID_CHUNK = 500


def _like_escape(text: str) -> str:
    """Escape LIKE wildcards so user input is matched literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DayOneDB:
    """Read-only access to the Day One database."""

    DEFAULT_DB_PATH = Path.home() / "Library/Group Containers/5U8NS4GX82.dayoneapp2/Data/Documents/DayOne.sqlite"

    def __init__(self, db_path: Optional[Path] = None):
        """Initialize database connection.

        Args:
            db_path: Path to Day One database. Uses default location if not specified.
        """
        self.db_path = db_path or self.DEFAULT_DB_PATH

        if not self.db_path.exists():
            raise DayOneDBError(
                f"Day One database not found at {self.db_path}. "
                "Make sure Day One is installed and has been run at least once."
            )

        # Discover tag join table structure (varies by Core Data version)
        self._tag_join_table: Optional[str] = None
        self._tag_entry_column: Optional[str] = None
        self._tag_tag_column: Optional[str] = None
        self._discover_tag_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a read-only connection, closing it even if the caller raises."""
        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to connect to Day One database: {e}")

        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _discover_tag_schema(self) -> None:
        """Discover the tag join table name and columns.

        Core Data generates join tables named Z_<n>TAGS, where <n> varies by
        schema version. Several tables can match that pattern (Day One also has
        Z_<n>EXCLUDETAGS and a books/tags table), so a candidate only counts if
        it has both an entry column and a tag column. Among valid candidates the
        most populated one wins, which keeps empty decoy tables from shadowing
        the real one.
        """
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT name FROM sqlite_master
                    WHERE type='table' AND name LIKE 'Z\\_%TAGS' ESCAPE '\\'
                    ORDER BY name
                """)
                candidates = [row[0] for row in cursor.fetchall()]

                best: Optional[tuple[int, str, str, str]] = None

                for table in candidates:
                    if "EXCLUDE" in table.upper():
                        continue

                    cursor.execute(f"PRAGMA table_info({table})")
                    columns = [row[1] for row in cursor.fetchall()]

                    entry_column = next((c for c in columns if "ENTRIES" in c.upper()), None)
                    tag_column = next(
                        (c for c in columns if "TAGS" in c.upper() and c != entry_column), None
                    )
                    if not entry_column or not tag_column:
                        continue

                    cursor.execute(f"SELECT COUNT(*) FROM {table}")
                    row_count = cursor.fetchone()[0]

                    if best is None or row_count > best[0]:
                        best = (row_count, table, entry_column, tag_column)

                if best:
                    _, self._tag_join_table, self._tag_entry_column, self._tag_tag_column = best

        except sqlite3.Error:
            # Tag discovery failed - continue without tags
            pass

    def _get_entry_tags(self, cursor: sqlite3.Cursor, entry_uuid: str) -> list[str]:
        """Get tags for a specific entry."""
        if not all([self._tag_join_table, self._tag_entry_column, self._tag_tag_column]):
            return []

        try:
            query = f"""
                SELECT t.ZNAME
                FROM ZTAG t
                JOIN {self._tag_join_table} jt ON t.Z_PK = jt.{self._tag_tag_column}
                JOIN ZENTRY e ON jt.{self._tag_entry_column} = e.Z_PK
                WHERE e.ZUUID = ?
            """
            cursor.execute(query, (entry_uuid,))
            return [row[0] for row in cursor.fetchall() if row[0]]
        except sqlite3.Error:
            return []

    def _decode_timezone(self, tz_blob) -> Optional[str]:
        """Decode timezone from database blob.

        Day One stores timezone as a binary plist or raw bytes.
        We try to extract a readable timezone string if possible.
        """
        if tz_blob is None:
            return None

        if isinstance(tz_blob, str):
            return tz_blob

        if isinstance(tz_blob, bytes):
            # Try to find a timezone string in the blob (e.g., "Europe/London")
            # Timezone strings are typically ASCII
            try:
                # Look for common timezone patterns
                decoded = tz_blob.decode("ascii", errors="ignore")
                # Find timezone-like patterns
                match = re.search(r"[A-Z][a-z]+/[A-Z][a-z_]+", decoded)
                if match:
                    return match.group(0)
                # Try simple decode
                return decoded.strip() if decoded.strip() else None
            except Exception:
                return None

        return None

    def _row_to_entry(self, row: sqlite3.Row, cursor: sqlite3.Cursor) -> Entry:
        """Convert a database row to an Entry object."""
        text_content = extract_text_content(row["rich_text"], row["markdown_text"])
        creation_date = core_data_to_datetime(row["creation_date"])

        # Prefer Day One's own calendar year over one derived from the timestamp.
        year = row["gregorian_year"]
        if year is None and creation_date:
            year = creation_date.year

        return Entry(
            uuid=row["uuid"],
            text=text_content or "",
            creation_date=creation_date,
            modified_date=core_data_to_datetime(row["modified_date"]),
            journal_name=row["journal_name"] or "Journal",
            tags=self._get_entry_tags(cursor, row["uuid"]),
            starred=bool(row["starred"]),
            has_location=bool(row["location"]),
            has_weather=bool(row["weather"]),
            timezone=self._decode_timezone(row["timezone"]),
            year=year,
            years_ago=(datetime.now().year - year) if year else None,
        )

    def read_recent_entries(self, limit: int = 10, journal: Optional[str] = None) -> list[Entry]:
        """Read recent journal entries.

        Args:
            limit: Maximum number of entries to return (1-50)
            journal: Optional journal name to filter by

        Returns:
            List of Entry objects ordered by creation date (newest first)
        """
        limit = max(1, min(50, limit))

        try:
            with self._connect() as conn:
                cursor = conn.cursor()

                query = f"SELECT {_ENTRY_COLUMNS} {_ENTRY_FROM}"
                params: list = []

                if journal:
                    query += " WHERE j.ZNAME = ?"
                    params.append(journal)

                query += " ORDER BY e.ZCREATIONDATE DESC LIMIT ?"
                params.append(limit)

                cursor.execute(query, params)
                return [self._row_to_entry(row, cursor) for row in cursor.fetchall()]

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to read entries: {e}")

    def search_entries(self, query_text: str, limit: int = 20, journal: Optional[str] = None) -> list[Entry]:
        """Search journal entries by text content.

        Matches against the entry's readable text only. The SQL LIKE is a
        prefilter over ZMARKDOWNTEXT; matching ZRICHTEXTJSON directly would hit
        Day One's internal JSON keys (attributes, embeddedObjects, contents...)
        and return entries that do not contain the search term at all. The
        handful of entries with no markdown are pulled in and checked against
        their extracted text instead.

        Args:
            query_text: Text to search for
            limit: Maximum number of entries to return (1-50)
            journal: Optional journal name to filter by

        Returns:
            List of matching Entry objects
        """
        limit = max(1, min(50, limit))

        if not query_text.strip():
            return []

        try:
            with self._connect() as conn:
                cursor = conn.cursor()

                query = f"""
                    SELECT {_ENTRY_COLUMNS} {_ENTRY_FROM}
                    WHERE (
                        e.ZMARKDOWNTEXT LIKE ? ESCAPE '\\'
                        OR e.ZMARKDOWNTEXT IS NULL
                        OR TRIM(e.ZMARKDOWNTEXT) = ''
                    )
                """
                params: list = [f"%{_like_escape(query_text)}%"]

                if journal:
                    query += " AND j.ZNAME = ?"
                    params.append(journal)

                query += " ORDER BY e.ZCREATIONDATE DESC"

                cursor.execute(query, params)

                # Authoritative match on extracted text, so rich-text-only
                # entries are handled and prefilter false positives are dropped.
                needle = query_text.lower()
                entries = []
                for row in cursor.fetchall():
                    entry = self._row_to_entry(row, cursor)
                    if needle in entry.text.lower():
                        entries.append(entry)
                        if len(entries) >= limit:
                            break

                return entries

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to search entries: {e}")

    def get_entry(self, uuid: str) -> Optional[Entry]:
        """Fetch a single entry by UUID.

        Args:
            uuid: The entry UUID

        Returns:
            The Entry, or None if no entry has that UUID
        """
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT {_ENTRY_COLUMNS} {_ENTRY_FROM} WHERE e.ZUUID = ?", (uuid,)
                )
                row = cursor.fetchone()
                return self._row_to_entry(row, cursor) if row else None

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to get entry: {e}")

    def list_journals(self) -> list[Journal]:
        """List all journals with entry counts.

        Returns:
            List of Journal objects with metadata
        """
        try:
            with self._connect() as conn:
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT
                        j.ZNAME as name,
                        j.ZUUIDFORAUXILIARYSYNC as uuid,
                        COUNT(e.Z_PK) as entry_count,
                        MAX(e.ZCREATIONDATE) as last_entry_date
                    FROM ZJOURNAL j
                    LEFT JOIN ZENTRY e ON e.ZJOURNAL = j.Z_PK
                    GROUP BY j.Z_PK, j.ZNAME, j.ZUUIDFORAUXILIARYSYNC
                    ORDER BY j.ZNAME
                """)

                return [
                    Journal(
                        name=row["name"] or "Journal",
                        uuid=row["uuid"] or "",
                        entry_count=row["entry_count"],
                        last_entry_date=core_data_to_datetime(row["last_entry_date"]),
                    )
                    for row in cursor.fetchall()
                ]

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to list journals: {e}")

    def get_entry_count(self, journal: Optional[str] = None) -> int:
        """Get total entry count.

        Args:
            journal: Optional journal name to filter by

        Returns:
            Number of entries
        """
        try:
            with self._connect() as conn:
                cursor = conn.cursor()

                if journal:
                    cursor.execute(
                        """
                        SELECT COUNT(*)
                        FROM ZENTRY e
                        JOIN ZJOURNAL j ON e.ZJOURNAL = j.Z_PK
                        WHERE j.ZNAME = ?
                    """,
                        (journal,),
                    )
                else:
                    cursor.execute("SELECT COUNT(*) FROM ZENTRY")

                return cursor.fetchone()[0]

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to count entries: {e}")

    def get_entries_on_this_day(
        self, date: Optional[str] = None, years_back: int = 5
    ) -> list[Entry]:
        """Get entries from this date in previous years ('On This Day').

        Filters on Day One's own ZGREGORIANMONTH/DAY columns, which record the
        calendar day in the entry's own timezone.

        Args:
            date: Target date in MM-DD or YYYY-MM-DD format. Defaults to today.
            years_back: How many years back to search (default 5)

        Returns:
            List of entries from this date across years
        """
        month, day = self._parse_month_day(date)
        years_back = max(0, years_back)
        earliest_year = datetime.now().year - years_back

        try:
            with self._connect() as conn:
                cursor = conn.cursor()

                cursor.execute(
                    f"""
                    SELECT {_ENTRY_COLUMNS} {_ENTRY_FROM}
                    WHERE e.ZGREGORIANMONTH = ?
                      AND e.ZGREGORIANDAY = ?
                      AND e.ZGREGORIANYEAR >= ?
                    ORDER BY e.ZGREGORIANYEAR DESC, e.ZCREATIONDATE DESC
                    """,
                    (month, day, earliest_year),
                )

                return [self._row_to_entry(row, cursor) for row in cursor.fetchall()]

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to get entries by date: {e}")

    @staticmethod
    def _parse_month_day(date: Optional[str]) -> tuple[int, int]:
        """Parse MM-DD or YYYY-MM-DD into (month, day). Defaults to today."""
        if date is None:
            today = datetime.now()
            return today.month, today.day

        parts = date.split("-")
        try:
            if len(parts) == 2:
                month, day = int(parts[0]), int(parts[1])
            elif len(parts) == 3:
                month, day = int(parts[1]), int(parts[2])
            else:
                raise ValueError
        except ValueError:
            raise DayOneDBError(f"Invalid date format: {date}. Use MM-DD or YYYY-MM-DD.")

        if not (1 <= month <= 12 and 1 <= day <= 31):
            raise DayOneDBError(f"Invalid date: {date}. Month must be 1-12 and day 1-31.")

        return month, day

    def get_entry_index_keys(self) -> dict[str, float]:
        """Get {uuid: modified_date} for every entry.

        Deliberately avoids the text columns so the whole journal can be scanned
        cheaply. Used by the FTS index to work out what changed, including
        entries that were deleted or edited on another device (whose modified
        date can predate the last sync).

        Returns:
            Mapping of entry UUID to raw Core Data modified timestamp
        """
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT ZUUID, ZMODIFIEDDATE FROM ZENTRY")
                return {row[0]: (row[1] if row[1] is not None else 0.0) for row in cursor.fetchall()}

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to read entry index keys: {e}")

    def get_entries_by_uuids(self, uuids: list[str]) -> list[Entry]:
        """Fetch full entries for the given UUIDs.

        Args:
            uuids: Entry UUIDs to fetch

        Returns:
            List of Entry objects (missing UUIDs are simply absent)
        """
        if not uuids:
            return []

        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                entries: list[Entry] = []

                for start in range(0, len(uuids), _UUID_CHUNK):
                    chunk = uuids[start : start + _UUID_CHUNK]
                    placeholders = ",".join("?" * len(chunk))
                    cursor.execute(
                        f"SELECT {_ENTRY_COLUMNS} {_ENTRY_FROM} WHERE e.ZUUID IN ({placeholders})",
                        chunk,
                    )
                    entries.extend(self._row_to_entry(row, cursor) for row in cursor.fetchall())

                return entries

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to fetch entries: {e}")

    def get_entries_modified_since(self, since_timestamp: float) -> list[Entry]:
        """Get all entries modified since a given timestamp.

        Used for incremental FTS index sync.

        Args:
            since_timestamp: Core Data timestamp (seconds since 2001-01-01).
                            Use 0 to get all entries.

        Returns:
            List of Entry objects modified after the timestamp
        """
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""
                    SELECT {_ENTRY_COLUMNS} {_ENTRY_FROM}
                    WHERE e.ZMODIFIEDDATE > ?
                    ORDER BY e.ZMODIFIEDDATE ASC
                    """,
                    (since_timestamp,),
                )
                return [self._row_to_entry(row, cursor) for row in cursor.fetchall()]

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to get modified entries: {e}")
