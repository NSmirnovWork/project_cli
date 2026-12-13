from __future__ import annotations

from pathlib import Path

from conftest import make_task

from project_cli.board import build_columns
from project_cli.workspace import Workspace


def _ids(columns) -> dict[str, list[str]]:
    return {column.key: [task.id for task in column.tasks] for column in columns}


def _finish(cli, task_id: str) -> None:
    cli("task", "update", task_id, "--check", "1", "--check", "2")
    cli("task", "complete", task_id, "--note", "Done.")


def test_columns_group_tasks_by_state(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    make_task(cli_json, "Child", "--depends-on", "TASK-001")
    make_task(cli_json, "Stuck")
    make_task(cli_json, "Working")
    make_task(cli_json, "Finished")
    cli("task", "update", "TASK-003", "--status", "blocked", "--note", "Blocked by: waiting for a decision.")
    cli("task", "update", "TASK-004", "--status", "in_progress")
    _finish(cli, "TASK-005")
    columns = _ids(build_columns(Workspace.load().tasks))
    assert columns == {
        "blocked": ["TASK-003"],
        "pending": ["TASK-002"],
        "ready": ["TASK-001"],
        "in_progress": ["TASK-004"],
        "done": ["TASK-005"],
    }


def test_done_column_limit_and_filters(workspace: Path, cli, cli_json):
    cli("epic", "create", "--title", "Live", "--description", "D.")
    for title in ("A", "B", "C"):
        make_task(cli_json, title, "--epic", "EPIC-001")
    make_task(cli_json, "Outside")
    for task_id in ("TASK-001", "TASK-002", "TASK-003"):
        _finish(cli, task_id)
    store = Workspace.load().tasks
    assert len(_ids(build_columns(store, done_limit=2))["done"]) == 2
    assert "done" not in _ids(build_columns(store, done_limit=0))
    assert _ids(build_columns(store, epic="EPIC-001"))["ready"] == []
    assert _ids(build_columns(store))["ready"] == ["TASK-004"]


def test_board_command_renders(workspace: Path, cli, cli_json, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    make_task(cli_json, "Base")
    make_task(cli_json, "Child", "--depends-on", "TASK-001")
    cli("task", "update", "TASK-001", "--check", "1")
    output = cli("task", "board").stdout
    for text in ("Blocked (0)", "Pending (1)", "Ready (1)", "In progress (0)", "Done (0)", "TASK-001", "criteria 1/2"):
        assert text in output
    assert "waits: TASK-001" in output
    assert "does not exist" in cli("task", "board", "--epic", "EPIC-009", expect=1).stderr
