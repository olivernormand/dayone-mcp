"""Day One database access layer.

Provides read-only access to the Day One SQLite database.
"""

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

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

    def _get_connection(self) -> sqlite3.Connection:
        """Get a read-only connection to the database."""
        try:
            # Use URI mode for read-only access
            uri = f"file:{self.db_path}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to connect to Day One database: {e}")

    def _discover_tag_schema(self) -> None:
        """Discover the tag join table name and columns.

        Core Data generates join tables with names like Z_XTAGS where X varies
        by schema version. We need to find the right table and columns.
        """
        try:
            conn = self._get_connection()
            cursor = conn.cursor()

            # Find tables matching the pattern Z_*TAGS
            cursor.execute("""
                SELECT name FROM sqlite_master
                WHERE type='table' AND name LIKE 'Z_%TAGS'
                ORDER BY name
            """)

            tables = [row[0] for row in cursor.fetchall()]
            conn.close()

            if not tables:
                # No tag join table found - tags won't work but we can continue
                return

            # Use the first matching table (usually there's only one)
            self._tag_join_table = tables[0]

            # Get column names for this table
            conn = self._get_connection()
            cursor = conn.cursor()
            cursor.execute(f"PRAGMA table_info({self._tag_join_table})")
            columns = [row[1] for row in cursor.fetchall()]
            conn.close()

            # Find the entry column (contains ENTRIES) and tag column (contains TAGS)
            for col in columns:
                if "ENTRIES" in col.upper():
                    self._tag_entry_column = col
                elif "TAGS" in col.upper():
                    self._tag_tag_column = col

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

    def _row_to_entry(self, row: sqlite3.Row, cursor: sqlite3.Cursor, include_years: bool = False) -> Entry:
        """Convert a database row to an Entry object."""
        text_content = extract_text_content(row["rich_text"], row["markdown_text"])
        creation_date = core_data_to_datetime(row["creation_date"])

        entry = Entry(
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
        )

        if include_years and creation_date:
            entry.year = creation_date.year
            entry.years_ago = datetime.now().year - creation_date.year

        return entry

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
            conn = self._get_connection()
            cursor = conn.cursor()

            query = """
                SELECT
                    e.ZUUID as uuid,
                    e.ZRICHTEXTJSON as rich_text,
                    e.ZMARKDOWNTEXT as markdown_text,
                    e.ZCREATIONDATE as creation_date,
                    e.ZMODIFIEDDATE as modified_date,
                    e.ZSTARRED as starred,
                    e.ZTIMEZONE as timezone,
                    j.ZNAME as journal_name,
                    e.ZLOCATION as location,
                    e.ZWEATHER as weather
                FROM ZENTRY e
                LEFT JOIN ZJOURNAL j ON e.ZJOURNAL = j.Z_PK
            """

            params: list = []
            if journal:
                query += " WHERE j.ZNAME = ?"
                params.append(journal)

            query += " ORDER BY e.ZCREATIONDATE DESC LIMIT ?"
            params.append(limit)

            cursor.execute(query, params)
            entries = [self._row_to_entry(row, cursor) for row in cursor.fetchall()]

            conn.close()
            return entries

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to read entries: {e}")

    def search_entries(self, query_text: str, limit: int = 20, journal: Optional[str] = None) -> list[Entry]:
        """Search journal entries by text content.

        Uses basic LIKE search on markdown and rich text content.

        Args:
            query_text: Text to search for
            limit: Maximum number of entries to return (1-50)
            journal: Optional journal name to filter by

        Returns:
            List of matching Entry objects
        """
        limit = max(1, min(50, limit))

        try:
            conn = self._get_connection()
            cursor = conn.cursor()

            query = """
                SELECT
                    e.ZUUID as uuid,
                    e.ZRICHTEXTJSON as rich_text,
                    e.ZMARKDOWNTEXT as markdown_text,
                    e.ZCREATIONDATE as creation_date,
                    e.ZMODIFIEDDATE as modified_date,
                    e.ZSTARRED as starred,
                    e.ZTIMEZONE as timezone,
                    j.ZNAME as journal_name,
                    e.ZLOCATION as location,
                    e.ZWEATHER as weather
                FROM ZENTRY e
                LEFT JOIN ZJOURNAL j ON e.ZJOURNAL = j.Z_PK
                WHERE (e.ZMARKDOWNTEXT LIKE ? OR e.ZRICHTEXTJSON LIKE ?)
            """

            search_pattern = f"%{query_text}%"
            params: list = [search_pattern, search_pattern]

            if journal:
                query += " AND j.ZNAME = ?"
                params.append(journal)

            query += " ORDER BY e.ZCREATIONDATE DESC LIMIT ?"
            params.append(limit)

            cursor.execute(query, params)
            entries = [self._row_to_entry(row, cursor) for row in cursor.fetchall()]

            conn.close()
            return entries

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to search entries: {e}")

    def list_journals(self) -> list[Journal]:
        """List all journals with entry counts.

        Returns:
            List of Journal objects with metadata
        """
        try:
            conn = self._get_connection()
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

            journals = []
            for row in cursor.fetchall():
                journals.append(
                    Journal(
                        name=row["name"] or "Journal",
                        uuid=row["uuid"] or "",
                        entry_count=row["entry_count"],
                        last_entry_date=core_data_to_datetime(row["last_entry_date"]),
                    )
                )

            conn.close()
            return journals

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
            conn = self._get_connection()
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

            count = cursor.fetchone()[0]
            conn.close()
            return count

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to count entries: {e}")

    def get_entries_on_this_day(
        self, date: Optional[str] = None, years_back: int = 5
    ) -> list[Entry]:
        """Get entries from this date in previous years ('On This Day').

        Args:
            date: Target date in MM-DD or YYYY-MM-DD format. Defaults to today.
            years_back: How many years back to search (default 5)

        Returns:
            List of entries from this date across years
        """
        try:
            # Parse date
            if date is None:
                target = datetime.now()
                month, day = target.month, target.day
            elif len(date) == 5 and "-" in date:  # MM-DD
                parts = date.split("-")
                month, day = int(parts[0]), int(parts[1])
            elif len(date) == 10:  # YYYY-MM-DD
                parts = date.split("-")
                month, day = int(parts[1]), int(parts[2])
            else:
                raise DayOneDBError(f"Invalid date format: {date}. Use MM-DD or YYYY-MM-DD.")

            conn = self._get_connection()
            cursor = conn.cursor()

            current_year = datetime.now().year

            # Build date range conditions for each year
            date_conditions = []
            params: list = []

            for year in range(current_year - years_back, current_year + 1):
                try:
                    start_date = datetime(year, month, day)
                    end_date = start_date + timedelta(days=1)

                    # Convert to Core Data timestamp
                    start_ts = start_date.timestamp() - 978307200
                    end_ts = end_date.timestamp() - 978307200

                    date_conditions.append("(e.ZCREATIONDATE >= ? AND e.ZCREATIONDATE < ?)")
                    params.extend([start_ts, end_ts])
                except ValueError:
                    # Invalid date for this year (e.g., Feb 29 in non-leap year)
                    continue

            if not date_conditions:
                return []

            query = f"""
                SELECT
                    e.ZUUID as uuid,
                    e.ZRICHTEXTJSON as rich_text,
                    e.ZMARKDOWNTEXT as markdown_text,
                    e.ZCREATIONDATE as creation_date,
                    e.ZMODIFIEDDATE as modified_date,
                    e.ZSTARRED as starred,
                    e.ZTIMEZONE as timezone,
                    j.ZNAME as journal_name,
                    e.ZLOCATION as location,
                    e.ZWEATHER as weather
                FROM ZENTRY e
                LEFT JOIN ZJOURNAL j ON e.ZJOURNAL = j.Z_PK
                WHERE ({' OR '.join(date_conditions)})
                ORDER BY e.ZCREATIONDATE DESC
            """

            cursor.execute(query, params)
            entries = [self._row_to_entry(row, cursor, include_years=True) for row in cursor.fetchall()]

            conn.close()
            return entries

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to get entries by date: {e}")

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
            conn = self._get_connection()
            cursor = conn.cursor()

            query = """
                SELECT
                    e.ZUUID as uuid,
                    e.ZRICHTEXTJSON as rich_text,
                    e.ZMARKDOWNTEXT as markdown_text,
                    e.ZCREATIONDATE as creation_date,
                    e.ZMODIFIEDDATE as modified_date,
                    e.ZSTARRED as starred,
                    e.ZTIMEZONE as timezone,
                    j.ZNAME as journal_name,
                    e.ZLOCATION as location,
                    e.ZWEATHER as weather
                FROM ZENTRY e
                LEFT JOIN ZJOURNAL j ON e.ZJOURNAL = j.Z_PK
                WHERE e.ZMODIFIEDDATE > ?
                ORDER BY e.ZMODIFIEDDATE ASC
            """

            cursor.execute(query, (since_timestamp,))
            entries = [self._row_to_entry(row, cursor) for row in cursor.fetchall()]

            conn.close()
            return entries

        except sqlite3.Error as e:
            raise DayOneDBError(f"Failed to get modified entries: {e}")
