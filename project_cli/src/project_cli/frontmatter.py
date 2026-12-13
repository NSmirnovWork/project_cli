"""Read and write Markdown files with a YAML frontmatter block."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

TIMESTAMP_TAG = "tag:yaml.org,2002:timestamp"
# ISO 8601 datetime with an explicit UTC offset (OKF v0.2, section 5).
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$")


def _without_timestamps(resolvers: dict) -> dict:
    return {key: [(tag, rx) for tag, rx in value if tag != TIMESTAMP_TAG] for key, value in resolvers.items()}


class _Loader(yaml.SafeLoader):
    """A safe loader that keeps dates and datetimes as the strings the author wrote."""


class _Dumper(yaml.SafeDumper):
    """A safe dumper that writes datetime strings without quotes."""


_Loader.yaml_implicit_resolvers = _without_timestamps(yaml.SafeLoader.yaml_implicit_resolvers)
_Dumper.yaml_implicit_resolvers = _without_timestamps(yaml.SafeDumper.yaml_implicit_resolvers)


class FrontmatterError(ValueError):
    """The frontmatter block is not valid."""


@dataclass
class Document:
    meta: dict | None
    """The frontmatter mapping. None when the file has no frontmatter block."""
    body: str
    body_line: int
    """The line number (1-based) of the first body line in the file."""


def parse(text: str) -> Document:
    text = text.lstrip("﻿")
    lines = text.split("\n")
    if not lines or lines[0].rstrip("\r") != "---":
        return Document(None, text, 1)
    for number in range(1, len(lines)):
        if lines[number].rstrip("\r") == "---":
            raw = "\n".join(lines[1:number])
            body = "\n".join(lines[number + 1 :])
            try:
                data = yaml.load(raw, Loader=_Loader)
            except yaml.YAMLError as exc:
                raise FrontmatterError(f"the YAML is not valid: {exc}") from exc
            if data is None:
                data = {}
            if not isinstance(data, dict):
                raise FrontmatterError("the frontmatter is not a YAML mapping")
            return Document(data, body, number + 2)
    raise FrontmatterError("the frontmatter has no closing '---' line")


def read(path: Path) -> Document:
    return parse(path.read_text(encoding="utf-8"))


def dump(meta: dict, body: str) -> str:
    raw = yaml.dump(meta, Dumper=_Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)
    return f"---\n{raw}---\n{body}"


def write_text(path: Path, text: str) -> None:
    """Write a UTF-8 file with LF line endings. Replace the old file only after the write is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temporary, path)


def is_timestamp(value: object) -> bool:
    return isinstance(value, str) and bool(TIMESTAMP_RE.match(value))
