"""Day One CLI wrapper for write operations."""

import os
import subprocess


class DayOneCLIError(Exception):
    """Exception raised for Day One CLI errors."""

    pass


class DayOneCLI:
    """Wrapper for Day One CLI write operations."""

    # Older installations ship the CLI as 'dayone2'.
    CANDIDATE_PATHS = ("dayone", "dayone2")

    def __init__(self, cli_path: str | None = None):
        """Initialize CLI wrapper.

        Args:
            cli_path: Path to Day One CLI. Falls back to $DAYONE_CLI_PATH, then
                to 'dayone' and 'dayone2' in turn.
        """
        candidates = [cli_path or os.environ.get("DAYONE_CLI_PATH")]
        if not candidates[0]:
            candidates = list(self.CANDIDATE_PATHS)

        errors = []
        for candidate in candidates:
            try:
                self._verify_cli(candidate)
                self.cli_path = candidate
                return
            except DayOneCLIError as e:
                errors.append(str(e))

        raise DayOneCLIError(
            f"Day One CLI not found (tried: {', '.join(candidates)}). "
            "Make sure Day One is installed and the CLI is available. "
            f"Details: {errors[-1]}"
        )

    @staticmethod
    def _verify_cli(cli_path: str) -> None:
        """Verify the given Day One CLI is available."""
        try:
            subprocess.run(
                [cli_path, "--version"],
                capture_output=True,
                text=True,
                check=True,
            )
        except FileNotFoundError:
            raise DayOneCLIError(f"Day One CLI '{cli_path}' not found.")
        except subprocess.CalledProcessError as e:
            raise DayOneCLIError(f"Day One CLI error: {e.stderr}")

    def create_entry(
        self,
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
            content: The entry text content
            journal: Optional journal name
            tags: Optional list of tags
            date: Optional date string (YYYY-MM-DD HH:MM:SS format)
            starred: Mark entry as starred
            latitude: Optional latitude coordinate
            longitude: Optional longitude coordinate
            timezone: Optional timezone string (e.g., 'Europe/London')
            all_day: Mark as all-day event
            attachments: Optional list of file paths to attach (max 10)

        Returns:
            UUID of the created entry

        Raises:
            DayOneCLIError: If entry creation fails
        """
        if not content.strip():
            raise DayOneCLIError("Entry content cannot be empty")

        # Validate attachments
        if attachments:
            if len(attachments) > 10:
                raise DayOneCLIError("Maximum 10 attachments allowed per entry")

            for attachment in attachments:
                if not os.path.exists(attachment):
                    raise DayOneCLIError(f"Attachment file not found: {attachment}")

        # Validate coordinates
        if (latitude is not None) != (longitude is not None):
            raise DayOneCLIError("Both latitude and longitude must be provided together")

        # Build command
        cmd = [self.cli_path]

        # Add attachments first (before other flags)
        if attachments:
            cmd.extend(["--attachments"] + attachments)

        # Add tags
        if tags:
            cmd.extend(["--tags"] + tags)

        # Add journal
        if journal:
            cmd.extend(["--journal", journal])

        # Add date
        if date:
            cmd.extend(["--date", date])

        # Add starred flag
        if starred:
            cmd.append("--starred")

        # Add coordinates
        if latitude is not None and longitude is not None:
            coord_str = f"{latitude} {longitude}"
            cmd.extend(["--coordinate", coord_str])

        # Add timezone
        if timezone:
            cmd.extend(["--time-zone", timezone])

        # Add all-day flag
        if all_day:
            cmd.append("--all-day")

        # Add the command and content
        cmd.extend(["new", content])

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=True,
            )

            # Extract UUID from output
            output = result.stdout.strip()
            if "uuid:" in output.lower():
                # Parse "Created new entry with uuid: XXXXX"
                uuid = output.split("uuid:")[-1].strip()
                return uuid
            else:
                return output

        except subprocess.CalledProcessError as e:
            raise DayOneCLIError(f"Failed to create entry: {e.stderr}")
