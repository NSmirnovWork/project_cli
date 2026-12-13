from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import make_task

from project_cli.config import ProjectError
from project_cli.config import load_config

BACKENDS = ["python"] + (["ripgrep"] if shutil.which("rg") else [])


@pytest.fixture(params=BACKENDS)
def backend(request, monkeypatch):
    if request.param == "python":
        monkeypatch.setenv("PROJECT_NO_RG", "1")
    else:
        monkeypatch.delenv("PROJECT_NO_RG", raising=False)
    return request.param


def search(cli, *args: str) -> dict:
    return json.loads(cli("search", *args, "--json").stdout)


def paths(result: dict) -> list[str]:
    return [item["path"] for item in result["results"]]


def test_unified_search_all_scopes(workspace: Path, cli, cli_json, backend):
    make_task(cli_json, "Match lifecycle timer")
    result = search(cli, "match lifecycle")
    kinds = [item["kind"] for item in result["results"]]
    assert kinds == sorted(kinds, key=["knowledge", "tasks", "code"].index)
    assert "okf/architecture/match-lifecycle.md" in paths(result)
    assert "tests/test_match.py" in paths(result)
    assert any(path.startswith(".tasks/tasks/TASK-001") for path in paths(result))
    assert "src/node_modules/skip.py" not in paths(result)


def test_search_scopes(workspace: Path, cli, cli_json, backend):
    make_task(cli_json, "Authentication token refresh")
    assert paths(search(cli, "authentication", "--in", "code")) == ["src/auth.py"]
    assert paths(search(cli, "authentication", "--in", "knowledge")) == []
    assert [p.split("/")[1] for p in paths(search(cli, "authentication", "--in", "tasks"))] == ["tasks"]


def test_search_lines_and_terms(workspace: Path, cli, backend):
    result = search(cli, "MatchLifecycle", "--in", "code")
    assert result["results"][0]["lines"] == [{"line": 1, "text": "class MatchLifecycle:"}]
    assert search(cli, "MatchLifecycle authentication", "--in", "code")["total_files"] == 0
    assert search(cli, '"match lifecycle"', "--in", "code")["total_files"] == 1


def test_search_regex_and_path(workspace: Path, cli, backend):
    assert paths(search(cli, "def \\w+\\(\\)", "--in", "code", "--regex")) == ["src/auth.py", "tests/test_match.py"]
    assert paths(search(cli, "def", "--in", "code", "--path", "tests/*")) == ["tests/test_match.py"]


def test_search_metadata_filters(workspace: Path, cli, cli_json, backend):
    make_task(cli_json, "Match lifecycle timer", "--tag", "ui")
    assert paths(search(cli, "lifecycle", "--status", "draft")) == ["okf/architecture/match-lifecycle.md"]
    assert paths(search(cli, "states", "--type", "Guide", "--in", "knowledge")) == []
    assert paths(search(cli, "states", "--type", "architecture", "--in", "knowledge")) == [
        "okf/architecture/match-lifecycle.md"
    ]
    tagged = paths(search(cli, "lifecycle", "--tag", "ui", "--in", "tasks"))
    assert len(tagged) == 1 and tagged[0].startswith(".tasks/tasks/")
    by_area = paths(search(cli, "lifecycle", "--area", "app"))
    assert len(by_area) == 1 and by_area[0].startswith(".tasks/")


def test_search_text_output(workspace: Path, cli):
    output = cli("search", "MatchLifecycle", "--in", "code").stdout
    assert "[code] src/match.py" in output
    assert "  1: class MatchLifecycle:" in output
    assert "1 files match. 1 are shown." in output
    assert cli("search", "nothing-here-xyz").stdout.strip() == "No matches."


def test_cli_errors(workspace: Path, cli):
    assert "scope 'web'" in cli("search", "x", "--in", "web", expect=1).stderr
    assert "query is empty" in cli("search", "  ", expect=1).stderr
    assert "regular expression" in cli("search", "(", "--regex", expect=1).stderr
    assert cli("task", "show", expect=2).exit_code == 2
    assert cli("task", "frobnicate", expect=2).exit_code == 2
    assert cli("--help").stdout.count("knowledge") >= 1


def test_help_for_all_commands(cli):
    for args in (
        [],
        ["context"],
        ["search"],
        ["validate"],
        ["knowledge"],
        ["knowledge", "list"],
        ["knowledge", "search"],
        ["knowledge", "show"],
        ["knowledge", "validate"],
        ["knowledge", "index"],
        ["task"],
        ["task", "list"],
        ["task", "search"],
        ["task", "ready"],
        ["task", "show"],
        ["task", "create"],
        ["task", "update"],
        ["task", "complete"],
        ["task", "archive"],
        ["task", "validate"],
        ["task", "index"],
        ["epic", "list"],
        ["epic", "create"],
    ):
        result = cli(*args, "--help")
        assert "Usage:" in result.stdout, args


def test_root_not_found(tmp_path: Path, monkeypatch, cli):
    monkeypatch.delenv("PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert "Cannot find project.toml" in cli("context", expect=1).stderr
    monkeypatch.setenv("PROJECT_ROOT", str(tmp_path))
    with pytest.raises(ProjectError):
        load_config()


def test_root_found_from_subdirectory(workspace: Path, monkeypatch):
    monkeypatch.delenv("PROJECT_ROOT", raising=False)
    monkeypatch.chdir(workspace / "src")
    assert load_config().root == workspace.resolve()


def test_context(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    data = cli_json("context")
    assert data["knowledge"]["concepts"] == 2
    assert data["knowledge"]["okf_version"] == "0.2"
    assert data["tasks"]["by_status"]["pending"] == 1
    assert data["tasks"]["ready"][0]["id"] == "TASK-001"
    assert data["instructions"][0]["headings"] == ["Commands"]
    text = cli("context").stdout
    assert "## Tasks" in text and "TASK-001" in text


def test_validate_command(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    assert "validate: OK. 0 errors, 0 warnings." in cli("validate").stdout
    (workspace / ".tasks" / "index.md").write_text("old\n", encoding="utf-8")
    assert "validate: OK. 0 errors, 1 warnings." in cli("validate").stdout
    assert cli("validate", "--strict", expect=1).exit_code == 1
    (workspace / "okf" / "guides" / "testing.md").write_text("---\ntitle: x\n---\n", encoding="utf-8")
    report = json.loads(cli("validate", "--json", expect=1).stdout)
    assert report["valid"] is False and report["errors"] >= 1
