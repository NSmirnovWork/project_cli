from __future__ import annotations

from pathlib import Path

import pytest
from conftest import describe
from conftest import make_task

from project_cli import frontmatter
from project_cli.workspace import Workspace


def test_create_writes_file_and_index(workspace: Path, cli_json):
    task = make_task(
        cli_json,
        "Add match timer",
        "--tag",
        "match",
        "--knowledge",
        "architecture/match-lifecycle",
        "--source",
        "src/match.py",
        "--priority",
        "high",
    )
    assert task["id"] == "TASK-001"
    assert task["status"] == "pending"
    path = workspace / task["path"]
    assert path.name == "TASK-001-add-match-timer.md"
    document = frontmatter.read(path)
    assert document.meta["knowledge"] == ["architecture/match-lifecycle"]
    assert document.meta["sources"] == ["src/match.py"]
    assert frontmatter.is_timestamp(document.meta["created"])
    assert "- [ ] First criterion." in document.body
    index = (workspace / ".tasks" / "index.md").read_text(encoding="utf-8")
    assert "[TASK-001](tasks/TASK-001-add-match-timer.md)" in index


def test_ids_are_unique_and_sequential(workspace: Path, cli_json):
    assert make_task(cli_json, "One")["id"] == "TASK-001"
    assert make_task(cli_json, "Two")["id"] == "TASK-002"


def test_create_refuses_duplicate_title(workspace: Path, cli, cli_json):
    make_task(cli_json, "Add match timer")
    result = cli(
        "task",
        "create",
        "--title",
        "add  match timer!",
        "--type",
        "bug",
        "--area",
        "app",
        "--description",
        describe("D."),
        "--criterion",
        "C.",
        expect=1,
    )
    assert "TASK-001 has the same title" in result.stderr
    cli(
        "task",
        "create",
        "--title",
        "add match timer",
        "--type",
        "bug",
        "--area",
        "app",
        "--description",
        describe("D."),
        "--criterion",
        "C.",
        "--allow-duplicate",
    )


def test_create_validates_references(workspace: Path, cli):
    base = [
        "task",
        "create",
        "--title",
        "X",
        "--type",
        "feature",
        "--area",
        "app",
        "--description",
        describe("D."),
        "--criterion",
        "C.",
    ]
    assert "does not exist" in cli(*base, "--depends-on", "TASK-099", expect=1).stderr
    assert "knowledge concept" in cli(*base, "--knowledge", "domain/none", expect=1).stderr
    assert "source path" in cli(*base, "--source", "src/none.py", expect=1).stderr
    assert (
        "area 'web'"
        in cli(*base[:-4], "--area", "web", "--description", describe("D."), "--criterion", "C.", expect=1).stderr
    )
    assert (
        "type 'epic'"
        in cli(
            *[
                "task",
                "create",
                "--title",
                "X",
                "--type",
                "epic",
                "--area",
                "app",
                "--description",
                describe("D."),
                "--criterion",
                "C.",
            ],
            expect=1,
        ).stderr
    )


def test_update_changes_only_given_fields(workspace: Path, cli_json):
    task = make_task(cli_json, "Add timer", "--tag", "keep")
    path = workspace / task["path"]
    before = frontmatter.read(path)
    updated = cli_json("task", "update", "TASK-001", "--priority", "low", "--tag", "extra", "--note", "Started work.")
    assert updated["priority"] == "low"
    assert updated["tags"] == ["keep", "extra"]
    after = frontmatter.read(path)
    assert after.meta["title"] == before.meta["title"]
    assert after.meta["created"] == before.meta["created"]
    assert "Started work." in after.body
    assert "_None._" not in after.body
    assert "### What to do\n\nDo Add timer." in after.body


def test_update_without_options_is_an_error(workspace: Path, cli, cli_json):
    make_task(cli_json, "Add timer")
    assert "Nothing to update" in cli("task", "update", "TASK-001", expect=1).stderr


def test_update_cannot_set_completed(workspace: Path, cli, cli_json):
    make_task(cli_json, "Add timer")
    assert "project task complete" in cli("task", "update", "TASK-001", "--status", "completed", expect=1).stderr


def test_start_requires_completed_dependencies(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    make_task(cli_json, "Child", "--depends-on", "TASK-001")
    result = cli("task", "update", "TASK-002", "--status", "in_progress", expect=1)
    assert "TASK-001" in result.stderr
    cli("task", "update", "TASK-001", "--status", "in_progress")


def test_blocked_task_cannot_start(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    cli("task", "update", "TASK-001", "--status", "blocked")
    assert "is blocked" in cli("task", "update", "TASK-001", "--status", "in_progress", expect=1).stderr
    cli("task", "update", "TASK-001", "--status", "pending")
    cli("task", "update", "TASK-001", "--status", "in_progress")


def test_dependency_cycle_is_refused(workspace: Path, cli, cli_json):
    make_task(cli_json, "A")
    make_task(cli_json, "B", "--depends-on", "TASK-001")
    result = cli("task", "update", "TASK-001", "--depends-on", "TASK-002", expect=1)
    assert "cycle" in result.stderr
    assert "cannot depend on itself" in cli("task", "update", "TASK-001", "--depends-on", "TASK-001", expect=1).stderr


def test_ready_detection(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base", "--priority", "low")
    make_task(cli_json, "Child", "--depends-on", "TASK-001")
    make_task(cli_json, "Urgent", "--priority", "critical")
    assert [task["id"] for task in cli_json("task", "ready")] == ["TASK-003", "TASK-001"]
    cli("task", "update", "TASK-001", "--check", "1", "--check", "2")
    cli("task", "complete", "TASK-001", "--note", "Done. Tests pass.")
    assert [task["id"] for task in cli_json("task", "ready")] == ["TASK-003", "TASK-002"]


def test_complete_requires_checked_criteria_and_note(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    result = cli("task", "complete", "TASK-001", "--note", "Done.", expect=1)
    assert "not checked: 1, 2" in result.stderr
    cli("task", "update", "TASK-001", "--check", "1", "--check", "2")
    assert "--note" in cli("task", "complete", "TASK-001", expect=1).stderr
    done = cli_json("task", "complete", "TASK-001", "--note", "Implemented. Tests pass.")
    assert done["status"] == "completed"
    assert done["archived"] is True
    assert (workspace / ".tasks" / "archive" / "TASK-001-base.md").is_file()
    assert "already" in cli("task", "complete", "TASK-001", expect=1).stderr


def test_complete_requires_completed_dependencies(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    make_task(cli_json, "Child", "--depends-on", "TASK-001")
    cli("task", "update", "TASK-002", "--check", "1", "--check", "2")
    assert "TASK-001" in cli("task", "complete", "TASK-002", "--note", "x", expect=1).stderr


def test_check_unknown_criterion(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    assert "criterion 5 does not exist" in cli("task", "update", "TASK-001", "--check", "5", expect=1).stderr


def test_list_filters_and_archive(workspace: Path, cli, cli_json):
    make_task(cli_json, "A", "--tag", "ui")
    make_task(cli_json, "B")
    cli("task", "update", "TASK-002", "--status", "cancelled")
    cli("task", "archive")
    assert [t["id"] for t in cli_json("task", "list")] == ["TASK-001"]
    assert [t["id"] for t in cli_json("task", "list", "--all")] == ["TASK-001", "TASK-002"]
    assert [t["id"] for t in cli_json("task", "list", "--tag", "ui")] == ["TASK-001"]
    assert cli_json("task", "list", "--status", "blocked") == []
    assert "status 'done'" in cli("task", "list", "--status", "done", expect=1).stderr


def test_show(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    data = cli_json("task", "show", "task-001")
    assert data["ready"] is True
    assert [c["number"] for c in data["criteria"]] == [1, 2]
    assert "Acceptance criteria: 0 of 2 checked." in cli("task", "show", "TASK-001").stdout
    assert "does not exist" in cli("task", "show", "TASK-404", expect=1).stderr


def test_task_search(workspace: Path, cli_json):
    make_task(cli_json, "Add match timer", "--tag", "match")
    make_task(cli_json, "Fix login")
    result = cli_json("task", "search", "match timer")
    assert [item["label"].split()[0] for item in result["results"]] == ["TASK-001"]
    assert cli_json("task", "search", "timer", "--status", "completed")["total_files"] == 0
    assert cli_json("task", "search", "login")["total_files"] == 1


def test_validate_finds_task_problems(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    tasks_dir = workspace / ".tasks" / "tasks"
    (tasks_dir / "TASK-001-copy.md").write_text(
        (tasks_dir / "TASK-001-base.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tasks_dir / "TASK-005-bad.md").write_text(
        "---\nid: TASK-005\ntitle: Bad\nstatus: done\npriority: medium\ntype: feature\narea: app\n"
        "depends_on: [TASK-404]\ncreated: 2026-11-28\nupdated: 2026-11-28T00:00:00Z\n---\n\nNo sections.\n",
        encoding="utf-8",
    )
    report = cli_json_fail(cli, "task", "validate")
    messages = [issue["message"] for issue in report["issues"]]
    assert any("used by more than one file" in m for m in messages)
    assert any("status 'done'" in m for m in messages)
    assert any("dependency TASK-404 does not exist" in m for m in messages)
    assert any("'created' must be an ISO 8601" in m for m in messages)
    assert any("Acceptance criteria" in m for m in messages)


def test_validate_finds_cycle_in_files(workspace: Path, cli, cli_json):
    make_task(cli_json, "A")
    make_task(cli_json, "B", "--depends-on", "TASK-001")
    path = next((workspace / ".tasks" / "tasks").glob("TASK-001-*.md"))
    document = frontmatter.read(path)
    document.meta["depends_on"] = ["TASK-002"]
    path.write_text(frontmatter.dump(document.meta, document.body), encoding="utf-8")
    report = cli_json_fail(cli, "task", "validate")
    assert any("cycle" in issue["message"] for issue in report["issues"])


def test_epics(workspace: Path, cli, cli_json):
    epic = cli_json("epic", "create", "--title", "Live scoring", "--description", "Group the live work.")
    assert epic["id"] == "EPIC-001"
    make_task(cli_json, "Add timer", "--epic", "EPIC-001")
    assert cli_json("epic", "list")[0]["tasks"] == 1
    assert "epic EPIC-009" in cli("task", "update", "TASK-001", "--epic", "EPIC-009", expect=1).stderr
    assert cli_json("task", "list", "--epic", "EPIC-001")[0]["id"] == "TASK-001"


def test_epic_status(workspace: Path, cli, cli_json):
    cli_json("epic", "create", "--title", "Live scoring", "--description", "Group the live work.")
    make_task(cli_json, "Add timer", "--epic", "EPIC-001")

    assert cli_json("epic", "update", "epic-001", "--status", "in_progress")["status"] == "in_progress"
    assert "already" in cli("epic", "update", "EPIC-001", "--status", "in_progress", expect=1).stderr
    assert "not valid" in cli("epic", "update", "EPIC-001", "--status", "blocked", expect=1).stderr
    assert "does not exist" in cli("epic", "update", "EPIC-009", "--status", "pending", expect=1).stderr
    for status in ("completed", "cancelled"):
        assert "TASK-001" in cli("epic", "update", "EPIC-001", "--status", status, expect=1).stderr

    cli("task", "update", "TASK-001", "--status", "cancelled")
    assert cli_json("epic", "update", "EPIC-001", "--status", "completed")["status"] == "completed"
    assert cli_json("epic", "list")[0]["status"] == "completed"
    assert "| Live scoring | completed |" in (workspace / ".tasks" / "index.md").read_text(encoding="utf-8")
    cli("task", "validate")


def test_store_round_trip_keeps_unknown_text(workspace: Path, cli_json):
    task = make_task(cli_json, "Base")
    path = workspace / task["path"]
    text = path.read_text(encoding="utf-8").replace(
        "## Implementation notes", "## Extra\n\nKeep me.\n\n## Implementation notes"
    )
    path.write_text(text, encoding="utf-8")
    Workspace.load().tasks.update("TASK-001", note="Note.")
    assert "## Extra\n\nKeep me." in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("description", "message"),
    [
        ("Do it.", "'### Context', '### What to do', '### Out of scope', '### How to verify'"),
        (describe("D.").replace("Why.", ""), "parts with text under each: '### Context'."),
        (describe("D.") + "\n\n## Notes\n\nX.", "cannot have '##' headings"),
    ],
)
def test_create_refuses_incomplete_description(workspace: Path, cli, description: str, message: str):
    result = cli(
        "task",
        "create",
        "--title",
        "X",
        "--type",
        "bug",
        "--area",
        "app",
        "--description",
        description,
        "--criterion",
        "C.",
        expect=1,
    )
    assert message in result.stderr
    assert not list((workspace / ".tasks").glob("tasks/*.md"))


def test_description_file_replaces_the_description(workspace: Path, cli, cli_json):
    task = make_task(cli_json, "Base")
    source = workspace / "description.md"
    source.write_text(describe("New steps."), encoding="utf-8-sig")
    cli("task", "update", "TASK-001", "--description-file", str(source))
    body = frontmatter.read(workspace / task["path"]).body
    assert "New steps." in body and "Do Base." not in body
    assert "- [ ] First criterion." in body and "## Implementation notes" in body
    both = cli("task", "update", "TASK-001", "--description", "x", "--description-file", str(source), expect=1)
    assert "not both" in both.stderr


def test_validate_warns_about_an_incomplete_description(workspace: Path, cli_json):
    task = make_task(cli_json, "Base")
    path = workspace / task["path"]
    text = path.read_text(encoding="utf-8").replace("### Out of scope", "Out of scope")
    path.write_text(text, encoding="utf-8")
    report = cli_json("task", "validate")
    assert [issue["message"] for issue in report["issues"]] == [
        "The description has no Out of scope part. Rewrite it with --description-file."
    ]


def cli_json_fail(cli, *args: str) -> dict:
    import json

    return json.loads(cli(*args, "--json", expect=1).stdout)


def test_complete_keep_stays_out_of_archive(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    cli("task", "update", "TASK-001", "--check", "1", "--check", "2")
    done = cli_json("task", "complete", "TASK-001", "--note", "Done.", "--keep")
    assert done["archived"] is False
    report = cli_json("task", "validate")
    assert any("not in the archive" in issue["message"] for issue in report["issues"])
    assert cli_json("task", "archive") == ["TASK-001"]


def test_cancel_moves_to_archive(workspace: Path, cli, cli_json):
    make_task(cli_json, "A")
    make_task(cli_json, "B")
    cancelled = cli_json("task", "update", "TASK-001", "--status", "cancelled", "--note", "Not needed.")
    assert cancelled["archived"] is True
    kept = cli_json("task", "update", "TASK-002", "--status", "cancelled", "--keep")
    assert kept["archived"] is False


def test_reopen_moves_task_back(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    cli("task", "update", "TASK-001", "--check", "1", "--check", "2")
    cli("task", "complete", "TASK-001", "--note", "Done.")
    assert "task reopen TASK-001" in cli("task", "update", "TASK-001", "--status", "pending", expect=1).stderr
    reopened = cli_json("task", "reopen", "TASK-001", "--note", "Bug found.")
    assert reopened["status"] == "pending"
    assert reopened["archived"] is False
    assert (workspace / ".tasks" / "tasks" / "TASK-001-base.md").is_file()
    assert "Bug found." in (workspace / ".tasks" / "tasks" / "TASK-001-base.md").read_text(encoding="utf-8")
    assert "open already" in cli("task", "reopen", "TASK-001", expect=1).stderr


def test_search_skips_archive_by_default(workspace: Path, cli, cli_json):
    make_task(cli_json, "Add match timer")
    cli("task", "update", "TASK-001", "--status", "cancelled")
    assert cli_json("task", "search", "timer")["total_files"] == 0
    assert cli_json("task", "search", "timer", "--all")["total_files"] == 1
    assert cli_json("search", "timer", "--in", "tasks")["total_files"] == 0
    assert cli_json("search", "timer", "--in", "tasks", "--include-archive")["total_files"] == 1


def test_index_does_not_list_archived_tasks(workspace: Path, cli, cli_json):
    make_task(cli_json, "Old work")
    make_task(cli_json, "New work")
    cli("task", "update", "TASK-001", "--status", "cancelled")
    index = (workspace / ".tasks" / "index.md").read_text(encoding="utf-8")
    assert "TASK-001" not in index
    assert "TASK-002" in index
    assert "| archived | 1 |" in index
    assert "| cancelled | 0 |" in index


def test_validate_ignores_stale_references_of_archived_tasks(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base", "--source", "src/auth.py", "--knowledge", "architecture/match-lifecycle")
    cli("task", "update", "TASK-001", "--check", "1", "--check", "2")
    cli("task", "complete", "TASK-001", "--note", "Done.")
    (workspace / "src" / "auth.py").unlink()
    report = cli_json("task", "validate")
    assert report["issues"] == []
    make_task(cli_json, "Next")
    assert cli_json("task", "show", "TASK-002")["id"] == "TASK-002"


def test_graph_shows_active_tasks_and_edges(workspace: Path, cli, cli_json):
    cli("epic", "create", "--title", "Live", "--description", "D.")
    make_task(cli_json, "Base", "--epic", "EPIC-001")
    make_task(cli_json, 'Say "hi"', "--depends-on", "TASK-001")
    make_task(cli_json, "Other")
    cli("task", "update", "TASK-003", "--status", "blocked")
    chart = cli("task", "graph").stdout
    assert chart.startswith("flowchart LR\n")
    assert 'subgraph EPIC_001["EPIC-001: Live"]' in chart
    assert 'TASK_001["TASK-001: Base<br/><i>ready</i>"]:::ready' in chart
    assert "TASK-002: Say #quot;hi#quot;<br/><i>pending</i>" in chart
    assert ":::blocked" in chart
    assert "TASK_001 --> TASK_002" in chart
    assert "classDef ready" in chart
    assert cli("task", "graph", "--markdown").stdout.startswith("```mermaid\nflowchart LR\n")


def test_graph_draws_archived_dependencies_as_context(workspace: Path, cli, cli_json):
    make_task(cli_json, "Base")
    make_task(cli_json, "Child", "--depends-on", "TASK-001")
    cli("task", "update", "TASK-001", "--check", "1", "--check", "2")
    cli("task", "complete", "TASK-001", "--note", "Done.")
    chart = cli("task", "graph").stdout
    assert 'TASK_001["TASK-001: Base<br/><i>completed</i>"]:::completed' in chart
    assert "TASK_002" in chart and "ready" in chart
    assert "TASK_001 --> TASK_002" in chart


def test_graph_filters_and_output(workspace: Path, cli, cli_json):
    cli("epic", "create", "--title", "Live", "--description", "D.")
    make_task(cli_json, "In epic", "--epic", "EPIC-001")
    make_task(cli_json, "Outside")
    chart = cli("task", "graph", "--epic", "epic-001").stdout
    assert "TASK_001" in chart and "TASK_002" not in chart
    assert "subgraph" not in cli("task", "graph", "--no-epics").stdout
    assert "does not exist" in cli("task", "graph", "--epic", "EPIC-009", expect=1).stderr
    assert "No tasks match" in cli("task", "graph", "--status", "blocked", expect=1).stderr
    assert "wrote .tasks/graph.md" in cli("task", "graph", "--output", ".tasks/graph.md").stdout
    text = (workspace / ".tasks" / "graph.md").read_text(encoding="utf-8")
    assert text.startswith("# Task dependencies\n") and "```mermaid\nflowchart LR\n" in text
