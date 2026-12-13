"""Validation results."""

from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass

ERROR = "error"
WARNING = "warning"


@dataclass(frozen=True)
class Issue:
    level: str
    """ERROR or WARNING."""
    path: str
    """The file path relative to the workspace root."""
    message: str
    line: int | None = None

    def format(self) -> str:
        location = f"{self.path}:{self.line}" if self.line else self.path
        return f"{self.level}: {location}: {self.message}"

    def to_dict(self) -> dict:
        return asdict(self)


def sort_issues(issues: list[Issue]) -> list[Issue]:
    return sorted(issues, key=lambda issue: (issue.path, issue.line or 0, issue.level, issue.message))
