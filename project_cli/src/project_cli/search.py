"""Full-text search in code, knowledge, and task files.

The search uses ripgrep (`rg`) when it is on the PATH. Else it uses a Python fallback. Set PROJECT_NO_RG=1
to use the fallback.

A query is a list of terms. A file matches when it contains all terms. The result shows the lines that
contain one or more of the terms. Matching ignores letter case. Put a phrase in quotes to keep it as one term.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from .config import ProjectError

SCOPES = ("all", "code", "knowledge", "tasks")
MAX_FILE_BYTES = 5_000_000
MAX_LINE_CHARS = 300
RG_BATCH = 200


@dataclass
class LineMatch:
    line: int
    text: str


@dataclass
class FileMatch:
    kind: str
    """code, knowledge, or tasks."""
    path: str
    """The path relative to the workspace root."""
    label: str = ""
    """The concept ID or task ID and the title."""
    lines: list[LineMatch] = field(default_factory=list)
    metadata_hit: bool = False

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "path": self.path,
            "label": self.label,
            "lines": [{"line": item.line, "text": item.text} for item in self.lines],
        }


def parse_query(query: str, regex: bool = False) -> list[str]:
    """Split a query into terms. In regex mode the full query is one regular expression."""
    if regex:
        if not query.strip():
            raise ProjectError("The search query is empty.")
        return [query]
    try:
        terms = shlex.split(query)
    except ValueError:
        terms = query.split()
    terms = [term for term in terms if term.strip()]
    if not terms:
        raise ProjectError("The search query is empty.")
    return terms


def ripgrep() -> str | None:
    if os.environ.get("PROJECT_NO_RG"):
        return None
    return shutil.which("rg")


def _excluded(name: str, exclude: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in exclude)


def _path_allowed(rel: str, exclude: tuple[str, ...], path_glob: str | None) -> bool:
    if any(_excluded(part, exclude) for part in rel.split("/")):
        return False
    return path_glob is None or fnmatch.fnmatch(rel, path_glob)


def _clip(text: str) -> str:
    text = text.rstrip("\r\n")
    return text if len(text) <= MAX_LINE_CHARS else text[:MAX_LINE_CHARS] + " [...]"


def _compile(terms: list[str], regex: bool) -> list[re.Pattern[str]]:
    try:
        return [re.compile(term if regex else re.escape(term), re.IGNORECASE) for term in terms]
    except re.error as exc:
        raise ProjectError(f"The regular expression is not valid: {exc}.") from exc


# Python fallback


def _walk(root: Path, targets: list[str], exclude: tuple[str, ...]):
    for target in targets:
        path = root / target
        if path.is_file():
            yield path
        elif path.is_dir():
            for directory, dirnames, filenames in os.walk(path):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not _excluded(d, exclude))
                for filename in sorted(filenames):
                    if not filename.startswith(".") and not _excluded(filename, exclude):
                        yield Path(directory) / filename


def _python_search(
    root: Path, targets: list[str], patterns: list[re.Pattern[str]], exclude: tuple[str, ...], path_glob: str | None
) -> dict[str, list[LineMatch]]:
    result: dict[str, list[LineMatch]] = {}
    for path in _walk(root, targets, exclude):
        rel = path.resolve().relative_to(root).as_posix()
        if not _path_allowed(rel, exclude, path_glob):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        if not all(pattern.search(text) for pattern in patterns):
            continue
        lines = [
            LineMatch(number, _clip(line))
            for number, line in enumerate(text.splitlines(), start=1)
            if any(pattern.search(line) for pattern in patterns)
        ]
        result[rel] = lines
    return result


# ripgrep


def _run_rg(rg: str, root: Path, args: list[str]) -> bytes:
    completed = subprocess.run([rg, *args], cwd=root, capture_output=True)
    if completed.returncode not in (0, 1):
        message = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ProjectError(f"ripgrep failed: {message}")
    return completed.stdout


def _rg_search(
    rg: str,
    root: Path,
    targets: list[str],
    terms: list[str],
    regex: bool,
    exclude: tuple[str, ...],
    path_glob: str | None,
) -> dict[str, list[LineMatch]]:
    base = ["--ignore-case", "--no-messages", "--null", "--no-config"]
    if not regex:
        base.append("--fixed-strings")
    for pattern in exclude:
        base += ["--glob", f"!{pattern}"]
    existing = [target for target in targets if (root / target).exists()]
    if not existing:
        return {}

    def batches(items: list[str]):
        for start in range(0, len(items), RG_BATCH):
            yield items[start : start + RG_BATCH]

    candidates: list[str] | None = None
    for term in terms:
        found: list[str] = []
        for batch in batches(existing if candidates is None else candidates):
            output = _run_rg(rg, root, [*base, "--files-with-matches", "-e", term, "--", *batch])
            found += [item.replace("\\", "/") for item in output.decode("utf-8", errors="replace").split("\0") if item]
        candidates = sorted({item.removeprefix("./") for item in found})
        candidates = [item for item in candidates if _path_allowed(item, exclude, path_glob)]
        if not candidates:
            return {}

    result: dict[str, list[LineMatch]] = {item: [] for item in candidates or []}
    pattern_args = [arg for term in terms for arg in ("-e", term)]
    for batch in batches(candidates or []):
        output = _run_rg(
            rg, root, [*base, "--line-number", "--with-filename", "--no-heading", *pattern_args, "--", *batch]
        )
        for raw in output.decode("utf-8", errors="replace").splitlines():
            if "\0" not in raw:
                continue
            path, rest = raw.split("\0", 1)
            number, _, text = rest.partition(":")
            key = path.replace("\\", "/").removeprefix("./")
            if key in result and number.isdigit():
                result[key].append(LineMatch(int(number), _clip(text)))
    return result


def search_files(
    root: Path,
    targets: list[str],
    terms: list[str],
    *,
    regex: bool = False,
    exclude: tuple[str, ...] = (),
    path_glob: str | None = None,
) -> dict[str, list[LineMatch]]:
    """Search the files and directories in `targets` (paths relative to `root`)."""
    patterns = _compile(terms, regex)
    rg = ripgrep()
    if rg:
        return _rg_search(rg, root, targets, terms, regex, exclude, path_glob)
    return _python_search(root, targets, patterns, exclude, path_glob)


def rank(matches: list[FileMatch]) -> list[FileMatch]:
    return sorted(matches, key=lambda item: (not item.metadata_hit, -len(item.lines), item.path))


def render(matches: list[FileMatch], limit: int, max_lines: int) -> str:
    if not matches:
        return "No matches."
    lines = []
    for item in matches[:limit]:
        header = f"[{item.kind}] {item.path}"
        if item.label:
            header += f"  ({item.label})"
        lines.append(header)
        for line in item.lines[:max_lines]:
            lines.append(f"  {line.line}: {line.text.strip()}")
        if len(item.lines) > max_lines:
            lines.append(f"  ... {len(item.lines) - max_lines} more lines")
    shown = min(limit, len(matches))
    lines.append(f"{len(matches)} files match. {shown} are shown.")
    return "\n".join(lines)
