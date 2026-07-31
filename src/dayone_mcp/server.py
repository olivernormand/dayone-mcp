"""Day One MCP Server using FastMCP."""

import sys

from fastmcp import FastMCP

from .db import DayOneDB, DayOneDBError, FTSIndex, FTSError
from .tools import DayOneCLI, DayOneCLIError

# Initialize FastMCP server
mcp = FastMCP("Day One")

# Initialize database, CLI, and FTS (lazy - will fail gracefully if not available)
_db: DayOneDB | None = None
_cli: DayOneCLI | None = None
_fts: FTSIndex | None = None


def get_db() -> DayOneDB:
    """Get or initialize the database connection."""
    global _db
    if _db is None:
        _db = DayOneDB()
    return _db


def get_cli() -> DayOneCLI:
    """Get or initialize the CLI wrapper."""
    global _cli
    if _cli is None:
        _cli = DayOneCLI()
    return _cli


def get_fts() -> FTSIndex:
    """Get or initialize the FTS index."""
    global _fts
    if _fts is None:
        _fts = FTSIndex()
    return _fts


# =============================================================================
# Read Tools (Database)
# =============================================================================


def _format_entry_text(text: str, full_text: bool, max_chars: int = 500) -> str:
    """Format entry text with optional truncation."""
    if full_text:
        return text
    if len(text) <= max_chars:
        return text.replace("\n", " ")
    return text[:max_chars].replace("\n", " ") + "..."


def _format_entry(entry, full_text: bool, prefix: str = "", indent: str = "   ") -> list[str]:
    """Render one entry as display lines.

    The UUID is included so it can be passed to get_entry for the full record.
    """
    date_str = entry.creation_date.strftime("%Y-%m-%d %H:%M") if entry.creation_date else "Unknown date"
    starred = " *" if entry.starred else ""
    tags = f" #{' #'.join(entry.tags)}" if entry.tags else ""

    return [
        f"{prefix}{date_str}{starred} [{entry.journal_name}] ({entry.uuid})",
        f"{indent}{_format_entry_text(entry.text, full_text)}{tags}\n",
    ]


@mcp.tool
def read_recent_entries(
    limit: int = 10,
    journal: str | None = None,
    full_text: bool = False,
) -> str:
    """Read recent journal entries from Day One.

    Args:
        limit: Maximum number of entries to return (1-50, default 10)
        journal: Optional journal name to filter by
        full_text: If True, returns complete entry text. If False, truncates to ~500 chars (default False)

    Returns:
        Formatted list of recent entries with metadata
    """
    try:
        db = get_db()
        entries = db.read_recent_entries(limit=limit, journal=journal)

        if not entries:
            return "No entries found."

        lines = [f"Found {len(entries)} recent entries:\n"]

        for i, entry in enumerate(entries, 1):
            lines.extend(_format_entry(entry, full_text, prefix=f"{i}. "))

        return "\n".join(lines)

    except DayOneDBError as e:
        return f"Error reading entries: {e}"


@mcp.tool
def search_entries(
    query: str,
    limit: int = 20,
    journal: str | None = None,
    full_text: bool = False,
) -> str:
    """Search journal entries using simple keyword matching.

    This performs a basic substring search - it finds entries containing
    the query text anywhere in the content. Case-insensitive.

    Examples:
        - "run" matches "running", "return", "run"
        - "morning coffee" matches entries whose text contains that substring

    Limitations:
        - No boolean operators (AND, OR, NOT)
        - No relevance ranking - results sorted by date (newest first)
        - No fuzzy/typo tolerance
        - Prefer fts_search for anything beyond a simple substring lookup

    Args:
        query: Text to search for (simple substring match)
        limit: Maximum number of entries to return (1-50, default 20)
        journal: Optional journal name to filter by
        full_text: If True, returns complete entry text. If False, truncates to ~500 chars (default False)

    Returns:
        Formatted list of matching entries, sorted by date (newest first)
    """
    try:
        db = get_db()
        entries = db.search_entries(query_text=query, limit=limit, journal=journal)

        if not entries:
            return f"No entries found matching '{query}'."

        lines = [f"Found {len(entries)} entries matching '{query}':\n"]

        for i, entry in enumerate(entries, 1):
            lines.extend(_format_entry(entry, full_text, prefix=f"{i}. "))

        return "\n".join(lines)

    except DayOneDBError as e:
        return f"Error searching entries: {e}"


@mcp.tool
def get_entry(uuid: str) -> str:
    """Retrieve a single journal entry in full by its UUID.

    UUIDs are shown in parentheses by search_entries, fts_search and
    read_recent_entries. Use this to read the complete text of an entry after
    finding it via a snippet.

    Args:
        uuid: The entry UUID

    Returns:
        The full entry with all metadata
    """
    try:
        db = get_db()
        entry = db.get_entry(uuid)

        if entry is None:
            return f"No entry found with UUID '{uuid}'."

        created = entry.creation_date.strftime("%Y-%m-%d %H:%M") if entry.creation_date else "Unknown"
        modified = entry.modified_date.strftime("%Y-%m-%d %H:%M") if entry.modified_date else "Unknown"

        lines = [
            f"Entry {entry.uuid}",
            f"  Journal:  {entry.journal_name}",
            f"  Created:  {created}",
            f"  Modified: {modified}",
        ]
        if entry.timezone:
            lines.append(f"  Timezone: {entry.timezone}")
        if entry.tags:
            lines.append(f"  Tags:     {', '.join(entry.tags)}")
        if entry.starred:
            lines.append("  Starred:  yes")
        if entry.has_location:
            lines.append("  Location: attached")
        if entry.has_weather:
            lines.append("  Weather:  attached")

        lines.append("")
        lines.append(entry.text)

        return "\n".join(lines)

    except DayOneDBError as e:
        return f"Error getting entry: {e}"


@mcp.tool
def list_journals() -> str:
    """List all Day One journals with entry counts.

    Returns:
        Formatted list of journals with metadata
    """
    try:
        db = get_db()
        journals = db.list_journals()

        if not journals:
            return "No journals found."

        lines = ["Your Day One Journals:\n"]

        for journal in journals:
            last_entry = ""
            if journal.last_entry_date:
                last_entry = f" (last entry: {journal.last_entry_date.strftime('%Y-%m-%d')})"

            lines.append(f"  {journal.name}: {journal.entry_count} entries{last_entry}")

        total = sum(j.entry_count for j in journals)
        lines.append(f"\nTotal: {len(journals)} journals, {total} entries")

        return "\n".join(lines)

    except DayOneDBError as e:
        return f"Error listing journals: {e}"


@mcp.tool
def get_entry_count(journal: str | None = None) -> str:
    """Get total entry count from Day One.

    Args:
        journal: Optional journal name to count entries for

    Returns:
        Entry count message
    """
    try:
        db = get_db()
        count = db.get_entry_count(journal=journal)

        journal_text = f" in '{journal}'" if journal else ""
        return f"Total entries{journal_text}: {count}"

    except DayOneDBError as e:
        return f"Error counting entries: {e}"


@mcp.tool
def get_entries_on_this_day(
    date: str | None = None,
    years_back: int = 5,
    full_text: bool = False,
) -> str:
    """Get entries from this date in previous years ('On This Day').

    Args:
        date: Target date in MM-DD or YYYY-MM-DD format. Defaults to today.
        years_back: How many years back to search (default 5)
        full_text: If True, returns complete entry text. If False, truncates to ~500 chars (default False)

    Returns:
        Formatted list of entries from this date across years
    """
    try:
        db = get_db()
        entries = db.get_entries_on_this_day(date=date, years_back=years_back)

        if not entries:
            date_str = date or "today"
            return f"No entries found for {date_str} in the past {years_back} years."

        # Group by year
        entries_by_year: dict[int, list] = {}
        for entry in entries:
            if entry.year:
                entries_by_year.setdefault(entry.year, []).append(entry)

        date_display = date or "today"
        lines = [f"On This Day ({date_display}) - Found {len(entries)} entries:\n"]

        for year in sorted(entries_by_year.keys(), reverse=True):
            year_entries = entries_by_year[year]
            years_ago = year_entries[0].years_ago

            if years_ago == 0:
                header = f"{year} (This year):"
            elif years_ago == 1:
                header = f"{year} (1 year ago):"
            else:
                header = f"{year} ({years_ago} years ago):"

            lines.append(header)

            for entry in year_entries:
                lines.extend(_format_entry(entry, full_text, prefix="  ", indent="  "))

        return "\n".join(lines)

    except DayOneDBError as e:
        return f"Error getting entries: {e}"


# =============================================================================
# Write Tools (CLI)
# =============================================================================


@mcp.tool
def create_entry(
    content: str,
    journal: str | None = None,
    tags: list[str] | None = None,
    date: str | None = None,
    starred: bool = False,
    latitude: float | None = None,
    longitude: float | None = None,
    timezone: str | None = None,
    all_day: bool = False,
    attachments: list[str] | None = None,
) -> str:
    """Create a new Day One journal entry.

    Args:
        content: The text content of the journal entry
        journal: Optional journal name (uses default if not specified)
        tags: Optional list of tags for the entry
        date: Optional date in YYYY-MM-DD HH:MM:SS format
        starred: Mark entry as starred/important
        latitude: Optional latitude coordinate (requires longitude)
        longitude: Optional longitude coordinate (requires latitude)
        timezone: Optional timezone (e.g., 'Europe/London')
        all_day: Mark as all-day event
        attachments: Optional list of file paths to attach (max 10)

    Returns:
        Success message with entry UUID
    """
    try:
        cli = get_cli()
        uuid = cli.create_entry(
            content=content,
            journal=journal,
            tags=tags,
            date=date,
            starred=starred,
            latitude=latitude,
            longitude=longitude,
            timezone=timezone,
            all_day=all_day,
            attachments=attachments,
        )

        attachment_msg = ""
        if attachments:
            attachment_msg = f" with {len(attachments)} attachment(s)"

        return f"Created entry{attachment_msg}. UUID: {uuid}"

    except DayOneCLIError as e:
        return f"Error creating entry: {e}"


# =============================================================================
# FTS Tools (Full-Text Search)
# =============================================================================


@mcp.tool
def fts_search(
    query: str,
    limit: int = 20,
    journal: str | None = None,
    starred_only: bool = False,
    year: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    full_text: bool = False,
) -> str:
    """Full-text search with relevance ranking.

    Uses FTS5 for fast, ranked search results. Must run fts_sync first
    to build/update the search index.

    Query syntax:
        - Basic terms: startup ideas (matches entries with both words)
        - Phrases: "morning run" (exact phrase match)
        - Prefix: build* (matches build, building, builder)
        - Boolean NOT: startup NOT fintech (has startup, excludes fintech)
        - Boolean AND: startup AND ideas (explicit AND, same as space)
        - Boolean OR: startup OR ideas (either term)
        - Proximity: NEAR(morning run, 5) (words within 5 tokens of each other)

    Note: "AND NOT" is not valid syntax - use just "NOT" instead.

    Results are ranked by relevance (BM25), not by date.

    Args:
        query: FTS5 search query (see syntax above)
        limit: Maximum number of results (1-50, default 20)
        journal: Optional journal name filter
        starred_only: Only return starred entries
        year: Optional year filter (e.g., 2024)
        date_from: Optional start date filter (YYYY-MM-DD)
        date_to: Optional end date filter (YYYY-MM-DD)
        full_text: If True, returns complete entry text instead of snippet

    Returns:
        Formatted search results with relevance-ranked snippets
    """
    try:
        fts = get_fts()
        results = fts.search(
            query=query,
            limit=limit,
            journal=journal,
            starred_only=starred_only,
            year=year,
            date_from=date_from,
            date_to=date_to,
        )

        if not results:
            return f"No entries found matching '{query}'. Have you run fts_sync?"

        lines = [f"Found {len(results)} results for '{query}':\n"]

        for i, result in enumerate(results, 1):
            date_str = result.creation_date.strftime("%Y-%m-%d") if result.creation_date else "Unknown"
            starred = " *" if result.starred else ""
            tags = f" #{' #'.join(result.tags)}" if result.tags else ""

            # Use full text or snippet based on parameter
            if full_text:
                display_text = result.text
            else:
                display_text = result.snippet  # Has >>> <<< markers around matches

            lines.append(f"{i}. {date_str}{starred} [{result.journal_name}] ({result.uuid})")
            lines.append(f"   {display_text}{tags}\n")

        return "\n".join(lines)

    except FTSError as e:
        return f"Search error: {e}"


@mcp.tool
def fts_sync(full_rebuild: bool = False) -> str:
    """Sync the search index with the Day One database.

    Run this to make new or modified entries searchable.
    The sync is incremental by default (only processes changes since last sync).

    Args:
        full_rebuild: If True, clears and rebuilds the entire index.
                     Use this if the index seems corrupted or out of sync.

    Returns:
        Sync statistics (entries added, updated, duration)
    """
    try:
        db = get_db()
        fts = get_fts()
        stats = fts.sync(dayone_db=db, full_rebuild=full_rebuild)

        mode = "Full rebuild" if full_rebuild else "Incremental sync"
        return (
            f"{mode} complete:\n"
            f"  Added: {stats.added}\n"
            f"  Updated: {stats.updated}\n"
            f"  Deleted: {stats.deleted}\n"
            f"  Total indexed: {stats.total_indexed}\n"
            f"  Duration: {stats.duration_ms}ms"
        )

    except (DayOneDBError, FTSError) as e:
        return f"Sync error: {e}"


@mcp.tool
def fts_stats() -> str:
    """Get search index statistics.

    Returns:
        Index statistics (entry count, last sync time, size)
    """
    try:
        fts = get_fts()
        stats = fts.get_stats()

        last_sync = stats.last_sync.strftime("%Y-%m-%d %H:%M:%S") if stats.last_sync else "Never"
        size_kb = stats.fts_db_size_bytes / 1024

        return (
            f"FTS Index Statistics:\n"
            f"  Indexed entries: {stats.indexed_entries}\n"
            f"  Last sync: {last_sync}\n"
            f"  Index size: {size_kb:.1f} KB"
        )

    except FTSError as e:
        return f"Error getting stats: {e}"


# =============================================================================
# Entry Point
# =============================================================================


def _sync_on_startup() -> None:
    """Run incremental FTS sync on startup."""
    try:
        db = get_db()
        fts = get_fts()
        stats = fts.sync(dayone_db=db, full_rebuild=False)
        if stats.added or stats.updated or stats.deleted:
            # stderr only: stdout is the JSON-RPC transport for stdio MCP
            # servers, and anything written there corrupts the protocol stream.
            print(
                f"FTS sync: added {stats.added}, updated {stats.updated}, "
                f"deleted {stats.deleted} entries",
                file=sys.stderr,
            )
    except Exception:
        # Don't fail startup if sync fails - FTS is optional
        pass


def main():
    """Run the MCP server."""
    _sync_on_startup()
    mcp.run()


if __name__ == "__main__":
    main()
