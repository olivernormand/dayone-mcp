"""FTS5 full-text search index for Day One entries.

This maintains a separate SQLite database with an FTS5 index
for fast, relevance-ranked full-text search.

The index is stored at ~/.dayone-mcp/fts_index.sqlite
and is completely separate from the Day One database.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..utils import core_data_to_datetime


class FTSError(Exception):
    """Exception raised for FTS operations."""

    pass


@dataclass
class SearchResult:
    """A search result with relevance ranking."""

    uuid: str
    snippet: str
    text: str  # Full entry text
    journal_name: str
    creation_date: Optional[datetime]
    starred: bool
    rank: float
    tags: list[str]


@dataclass
class SyncStats:
    """Statistics from a sync operation."""

    added: int
    updated: int
    deleted: int
    total_indexed: int
    duration_ms: int


@dataclass
class IndexStats:
    """Statistics about the FTS index."""

    indexed_entries: int
    last_sync: Optional[datetime]
    fts_db_size_bytes: int


class FTSIndex:
    """Manages the FTS5 search index."""

    DEFAULT_PATH = Path.home() / ".dayone-mcp" / "fts_index.sqlite"

    def __init__(self, index_path: Optional[Path] = None):
        """Initialize FTS index.

        Args:
            index_path: Path to FTS database. Uses default if not specified.
        """
        self.index_path = index_path or self.DEFAULT_PATH
        self._ensure_directory()
        self._ensure_schema()

    def _ensure_directory(self) -> None:
        """Create the index directory if it doesn't exist."""
        self.index_path.parent.mkdir(parents=True, exist_ok=True)

    def _get_connection(self) -> sqlite3.Connection:
        """Get a connection to the FTS database."""
        try:
            conn = sqlite3.connect(self.index_path)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error as e:
            raise FTSError(f"Failed to connect to FTS database: {e}")

    def _ensure_schema(self) -> None:
        """Create FTS tables if they don't exist."""
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            # Metadata table for sync state
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sync_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)

            # FTS5 virtual table for full-text search
            # tokenize='porter unicode61' gives us:
            # - Porter stemming (running -> run)
            # - Unicode support
            cursor.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                    uuid UNINDEXED,
                    journal_name,
                    text,
                    tags,
                    creation_date UNINDEXED,
                    starred UNINDEXED,
                    year UNINDEXED,
                    tokenize='porter unicode61'
                )
            """)

            # Track indexed entries for incremental sync
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS indexed_entries (
                    uuid TEXT PRIMARY KEY,
                    modified_date REAL
                )
            """)

            conn.commit()
        except sqlite3.Error as e:
            raise FTSError(f"Failed to create FTS schema: {e}")
        finally:
            conn.close()

    def _get_last_sync_time(self, conn: sqlite3.Connection) -> float:
        """Get the last sync timestamp."""
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM sync_meta WHERE key = 'last_sync_time'")
        row = cursor.fetchone()
        return float(row["value"]) if row else 0.0

    def _set_last_sync_time(self, conn: sqlite3.Connection, timestamp: float) -> None:
        """Set the last sync timestamp."""
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR REPLACE INTO sync_meta (key, value) VALUES ('last_sync_time', ?)",
            (str(timestamp),),
        )

    def _is_indexed(self, conn: sqlite3.Connection, uuid: str) -> bool:
        """Check if an entry is already indexed."""
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM indexed_entries WHERE uuid = ?", (uuid,))
        return cursor.fetchone() is not None

    def _delete_entry(self, conn: sqlite3.Connection, uuid: str) -> None:
        """Delete an entry from the index."""
        cursor = conn.cursor()
        cursor.execute("DELETE FROM entries_fts WHERE uuid = ?", (uuid,))
        cursor.execute("DELETE FROM indexed_entries WHERE uuid = ?", (uuid,))

    def _insert_entry(
        self,
        conn: sqlite3.Connection,
        uuid: str,
        journal_name: str,
        text: str,
        tags: list[str],
        creation_date: Optional[float],
        starred: bool,
        year: Optional[int],
        modified_date: float,
    ) -> None:
        """Insert an entry into the index."""
        cursor = conn.cursor()

        # Insert into FTS table
        cursor.execute(
            """
            INSERT INTO entries_fts (uuid, journal_name, text, tags, creation_date, starred, year)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uuid,
                journal_name,
                text,
                " ".join(tags),  # Space-separated for FTS
                creation_date,
                1 if starred else 0,
                year,
            ),
        )

        # Track in indexed_entries
        cursor.execute(
            "INSERT OR REPLACE INTO indexed_entries (uuid, modified_date) VALUES (?, ?)",
            (uuid, modified_date),
        )

    def sync(self, dayone_db, full_rebuild: bool = False) -> SyncStats:
        """Sync entries from Day One database to FTS index.

        Args:
            dayone_db: DayOneDB instance to read from
            full_rebuild: If True, clears and rebuilds entire index

        Returns:
            SyncStats with counts of added/updated/deleted entries
        """
        import time

        start_time = time.time()

        conn = self._get_connection()
        cursor = conn.cursor()

        added = 0
        updated = 0
        deleted = 0

        try:
            if full_rebuild:
                # Clear everything
                cursor.execute("DELETE FROM entries_fts")
                cursor.execute("DELETE FROM indexed_entries")
                cursor.execute("DELETE FROM sync_meta")
                conn.commit()
                last_sync = 0.0
            else:
                last_sync = self._get_last_sync_time(conn)

            # Get entries modified since last sync
            entries = dayone_db.get_entries_modified_since(last_sync)

            for entry in entries:
                if self._is_indexed(conn, entry.uuid):
                    self._delete_entry(conn, entry.uuid)
                    updated += 1
                else:
                    added += 1

                # Get creation date as Core Data timestamp for storage
                creation_ts = None
                if entry.creation_date:
                    creation_ts = entry.creation_date.timestamp() - 978307200

                # Get modified date as Core Data timestamp
                modified_ts = 0.0
                if entry.modified_date:
                    modified_ts = entry.modified_date.timestamp() - 978307200

                self._insert_entry(
                    conn,
                    uuid=entry.uuid,
                    journal_name=entry.journal_name,
                    text=entry.text,
                    tags=entry.tags,
                    creation_date=creation_ts,
                    starred=entry.starred,
                    year=entry.creation_date.year if entry.creation_date else None,
                    modified_date=modified_ts,
                )

            # Update sync time to now (as Core Data timestamp)
            now_ts = time.time() - 978307200
            self._set_last_sync_time(conn, now_ts)

            conn.commit()

            # Get total count
            cursor.execute("SELECT COUNT(*) FROM indexed_entries")
            total = cursor.fetchone()[0]

            duration_ms = int((time.time() - start_time) * 1000)

            return SyncStats(
                added=added,
                updated=updated,
                deleted=deleted,
                total_indexed=total,
                duration_ms=duration_ms,
            )

        except sqlite3.Error as e:
            conn.rollback()
            raise FTSError(f"Sync failed: {e}")
        finally:
            conn.close()

    def search(
        self,
        query: str,
        limit: int = 20,
        journal: Optional[str] = None,
        starred_only: bool = False,
        year: Optional[int] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
    ) -> list[SearchResult]:
        """Search the FTS index.

        Args:
            query: FTS5 query string. Supports:
                - Basic terms: startup ideas
                - Phrases: "morning run"
                - Prefix: build*
                - Boolean NOT: startup NOT fintech
                - Boolean AND/OR: startup AND ideas, startup OR ideas
                - Proximity: NEAR(morning run, 5)
            limit: Maximum results to return
            journal: Optional journal name filter
            starred_only: Only return starred entries
            year: Optional year filter
            date_from: Optional start date (YYYY-MM-DD)
            date_to: Optional end date (YYYY-MM-DD)

        Returns:
            List of SearchResult objects, ranked by relevance
        """
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            # Build query
            sql = """
                SELECT
                    uuid,
                    snippet(entries_fts, 2, '>>>', '<<<', '...', 40) as snippet,
                    text,
                    journal_name,
                    creation_date,
                    starred,
                    tags,
                    bm25(entries_fts) as rank
                FROM entries_fts
                WHERE entries_fts MATCH ?
            """

            params: list = [query]

            if journal:
                sql += " AND journal_name = ?"
                params.append(journal)

            if starred_only:
                sql += " AND starred = 1"

            if year:
                sql += " AND year = ?"
                params.append(year)

            if date_from:
                # Convert YYYY-MM-DD to Core Data timestamp
                from_dt = datetime.strptime(date_from, "%Y-%m-%d")
                from_ts = from_dt.timestamp() - 978307200
                sql += " AND creation_date >= ?"
                params.append(from_ts)

            if date_to:
                # Convert YYYY-MM-DD to Core Data timestamp (end of day)
                to_dt = datetime.strptime(date_to, "%Y-%m-%d")
                to_dt = to_dt.replace(hour=23, minute=59, second=59)
                to_ts = to_dt.timestamp() - 978307200
                sql += " AND creation_date <= ?"
                params.append(to_ts)

            sql += " ORDER BY rank LIMIT ?"
            params.append(limit)

            cursor.execute(sql, params)

            results = []
            for row in cursor.fetchall():
                results.append(
                    SearchResult(
                        uuid=row["uuid"],
                        snippet=row["snippet"],
                        text=row["text"] or "",
                        journal_name=row["journal_name"],
                        creation_date=core_data_to_datetime(row["creation_date"]),
                        starred=bool(row["starred"]),
                        rank=row["rank"],
                        tags=row["tags"].split() if row["tags"] else [],
                    )
                )

            return results

        except sqlite3.OperationalError as e:
            # FTS5 query syntax errors
            raise FTSError(f"Search query error: {e}")
        except sqlite3.Error as e:
            raise FTSError(f"Search failed: {e}")
        finally:
            conn.close()

    def get_stats(self) -> IndexStats:
        """Get statistics about the FTS index."""
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            # Count indexed entries
            cursor.execute("SELECT COUNT(*) FROM indexed_entries")
            count = cursor.fetchone()[0]

            # Get last sync time
            last_sync_ts = self._get_last_sync_time(conn)
            last_sync = core_data_to_datetime(last_sync_ts) if last_sync_ts > 0 else None

            # Get file size
            size = self.index_path.stat().st_size if self.index_path.exists() else 0

            return IndexStats(
                indexed_entries=count,
                last_sync=last_sync,
                fts_db_size_bytes=size,
            )

        except sqlite3.Error as e:
            raise FTSError(f"Failed to get stats: {e}")
        finally:
            conn.close()
