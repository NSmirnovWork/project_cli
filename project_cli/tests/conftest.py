from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from project_cli.cli import app

CONFIG = """
[project]
name = "Sample"

[paths]
knowledge = "okf"
tasks = ".tasks"
instructions = ["CLAUDE.md"]

[code]
paths = ["src", "tests"]
exclude = ["node_modules", ".env"]

[tasks]
areas = ["app", "workspace"]

[structure]
"src" = "Source code."
"""

CONCEPT = """---
type: Architecture
title: {title}
description: {description}
tags: [match]
status: draft
generated: {{ by: test_agent/1.0, at: 2026-11-28T00:00:00Z }}
sources:
  - id: code
    resource: ../../src/match.py
---

# Overview

The match lifecycle has states.[^code] See [the guide](/guides/testing.md) and [code](../../src/match.py#L1).

[^code]: Match source.
"""

GUIDE = """---
type: Guide
title: Testing
description: How to run the tests.
generated: { by: test_agent/1.0, at: 2026-11-28T00:00:00Z }
---

Run `pytest`. See [architecture](/architecture/match-lifecycle.md).
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    write(tmp_path / "project.toml", CONFIG)
    write(tmp_path / "CLAUDE.md", "# Rules\n\n## Commands\n\nRun tests.\n")
    write(tmp_path / "src" / "match.py", "class MatchLifecycle:\n    state = 'created'\n")
    write(tmp_path / "src" / "auth.py", "def authentication():\n    return 'token'\n")
    write(tmp_path / "src" / "node_modules" / "skip.py", "MatchLifecycle authentication\n")
    write(tmp_path / "tests" / "test_match.py", "def test_lifecycle():\n    assert 'match lifecycle'\n")
    okf = tmp_path / "okf"
    write(
        okf / "index.md",
        '---\nokf_version: "0.2"\n---\n\n# Categories\n\n'
        "* [Architecture](architecture/) - A\n* [Guides](guides/) - G\n",
    )
    write(
        okf / "architecture" / "match-lifecycle.md",
        CONCEPT.format(title="Match lifecycle", description="The states of a match."),
    )
    write(okf / "guides" / "testing.md", GUIDE)
    write(okf / "log.md", "# Log\n\n## 2026-11-28\n* **Creation**: Initial bundle.\n")
    monkeypatch.setenv("PROJECT_ROOT", str(tmp_path))
    from project_cli.workspace import Workspace

    Workspace.load().bundle.write_indexes()
    return tmp_path


@pytest.fixture
def cli():
    runner = CliRunner()

    def run(*args: str, expect: int | None = 0):
        result = runner.invoke(app, list(args))
        if expect is not None:
            assert result.exit_code == expect, (result.exit_code, result.stdout, result.stderr)
        return result

    return run


@pytest.fixture
def cli_json(cli):
    def run(*args: str):
        return json.loads(cli(*args, "--json").stdout)

    return run


def describe(what: str) -> str:
    """A description with all required parts."""
    return (
        f"### Context\n\nWhy.\n\n### What to do\n\n{what}\n\n"
        "### Out of scope\n\nNothing else.\n\n### How to verify\n\nRun the tests."
    )


def make_task(cli_json, title: str, *extra: str) -> dict:
    return cli_json(
        "task",
        "create",
        "--title",
        title,
        "--type",
        "feature",
        "--area",
        "app",
        "--description",
        describe(f"Do {title}."),
        "--criterion",
        "First criterion.",
        "--criterion",
        "Second criterion.",
        *extra,
    )
