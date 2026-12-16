"""The `project` command line interface.

Exit codes: 0 = success, 1 = the operation failed or the validation found errors, 2 = the command usage is not
correct.
"""

from __future__ import annotations

import functools
import json
import sys
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from .config import ProjectError
from .issues import ERROR
from .issues import WARNING
from .issues import Issue
from .okf import LIFECYCLE_STATUSES
from .okf import OKF_VERSION
from .search import SCOPES
from .search import render as render_matches
from .tasks import DESCRIPTION_PARTS
from .tasks import EPIC_STATUSES
from .tasks import PRIORITIES
from .tasks import TASK_STATUSES
from .tasks import TASK_TYPES
from .tasks import Task
from .workspace import SearchFilters
from .workspace import Workspace
from .workspace import render_context

app = typer.Typer(
    help="Read, search, and change the project knowledge (OKF) and task files. "
    "Run the commands in the workspace (the directory with project.toml, or a subdirectory).",
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
knowledge_app = typer.Typer(help="Read and validate the OKF knowledge bundle.", no_args_is_help=True)
task_app = typer.Typer(help="Read, create, and change task files.", no_args_is_help=True)
epic_app = typer.Typer(help="Read, create, and update epics. An epic groups related tasks.", no_args_is_help=True)
app.add_typer(knowledge_app, name="knowledge")
app.add_typer(task_app, name="task")
app.add_typer(epic_app, name="epic")

JsonOption = Annotated[bool, typer.Option("--json", help="Write the output as JSON.")]
StrictOption = Annotated[bool, typer.Option("--strict", help="Also fail (exit code 1) when there are warnings.")]
LimitOption = Annotated[int, typer.Option("--limit", min=1, help="The maximum number of files to show.")]
LinesOption = Annotated[
    int, typer.Option("--max-lines", min=1, help="The maximum number of lines to show for each file.")
]
RegexOption = Annotated[bool, typer.Option("--regex", help="Use the query as one regular expression.")]
PathOption = Annotated[
    str | None, typer.Option("--path", help="Search only paths that match this glob, for example 'app/src/*'.")
]


def handle_errors(function):
    """Show a ProjectError as 'error: <message>' on stderr and exit with code 1."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ProjectError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=1) from None

    return wrapper


def _print_json(data) -> None:
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


def _workspace() -> Workspace:
    return Workspace.load()


def _check_values(values: list[str] | None, choices: tuple[str, ...], name: str) -> tuple[str, ...]:
    values = tuple(values or ())
    for value in values:
        if value not in choices:
            raise ProjectError(f"The {name} '{value}' is not valid. Use one of: {', '.join(choices)}.")
    return values


def _table(rows: list[list[str]], headers: list[str]) -> str:
    widths = [max(len(str(row[i])) for row in [headers, *rows]) for i in range(len(headers))]
    lines = ["  ".join(str(value).ljust(widths[i]) for i, value in enumerate(row)).rstrip() for row in [headers, *rows]]
    return "\n".join(lines)


def _report(issues: list[Issue], as_json: bool, strict: bool, scope: str) -> None:
    errors = sum(1 for issue in issues if issue.level == ERROR)
    warnings = sum(1 for issue in issues if issue.level == WARNING)
    failed = errors > 0 or (strict and warnings > 0)
    if as_json:
        _print_json(
            {
                "scope": scope,
                "valid": not failed,
                "errors": errors,
                "warnings": warnings,
                "issues": [issue.to_dict() for issue in issues],
            }
        )
    else:
        for issue in issues:
            typer.echo(issue.format())
        result = "FAILED" if failed else "OK"
        typer.echo(f"{scope}: {result}. {errors} errors, {warnings} warnings.")
    if failed:
        raise typer.Exit(code=1)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"project {__version__} (OKF {OKF_VERSION})")
        raise typer.Exit()


@app.callback()
def root(
    version: Annotated[
        bool, typer.Option("--version", callback=_version_callback, is_eager=True, help="Show the version and stop.")
    ] = False,
) -> None:
    """Project knowledge and task management."""


# Top-level commands


@app.command()
@handle_errors
def context(as_json: JsonOption = False) -> None:
    """Show the project structure, source directories, knowledge entry points, task statistics, and instructions."""
    data = _workspace().context()
    if as_json:
        _print_json(data)
    else:
        typer.echo(render_context(data))


@app.command()
@handle_errors
def search(
    query: Annotated[str, typer.Argument(help="The search terms. A file must contain all terms.")],
    scope: Annotated[str, typer.Option("--in", help=f"Where to search: {', '.join(SCOPES)}.")] = "all",
    status: Annotated[list[str] | None, typer.Option("--status", help="Knowledge or task status. Repeat it.")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Required tag. Repeat it.")] = None,
    type_: Annotated[list[str] | None, typer.Option("--type", help="OKF type or task type. Repeat it.")] = None,
    area: Annotated[list[str] | None, typer.Option("--area", help="Task area. Repeat it.")] = None,
    priority: Annotated[list[str] | None, typer.Option("--priority", help="Task priority. Repeat it.")] = None,
    path: PathOption = None,
    regex: RegexOption = False,
    include_archive: Annotated[bool, typer.Option("--include-archive", help="Also search the archived tasks.")] = False,
    limit: LimitOption = 20,
    max_lines: LinesOption = 5,
    as_json: JsonOption = False,
) -> None:
    """Search the code, knowledge, and task files. Archived tasks are skipped unless --include-archive is given.

    Metadata filters (--status, --tag, --type, --area, --priority) apply to knowledge and task files only.
    When you give a metadata filter, the search does not include code.
    """
    filters = SearchFilters(
        tuple(status or ()),
        tuple(tag or ()),
        tuple(type_ or ()),
        tuple(area or ()),
        tuple(priority or ()),
        include_archive=include_archive,
    )
    matches = _workspace().search(query, scope, filters, regex=regex, path_glob=path)
    _show_matches(matches, limit, max_lines, as_json)


def _show_matches(matches, limit: int, max_lines: int, as_json: bool) -> None:
    if as_json:
        _print_json(
            {
                "total_files": len(matches),
                "results": [
                    {**item.to_dict(), "lines": item.to_dict()["lines"][:max_lines]} for item in matches[:limit]
                ],
            }
        )
    else:
        typer.echo(render_matches(matches, limit, max_lines))


@app.command()
@handle_errors
def validate(as_json: JsonOption = False, strict: StrictOption = False) -> None:
    """Validate the OKF documents and the task files: metadata, IDs, links, source paths, and dependencies."""
    _report(_workspace().validate(), as_json, strict, "validate")


# Knowledge commands


@knowledge_app.command("list")
@handle_errors
def knowledge_list(
    type_: Annotated[list[str] | None, typer.Option("--type", help="OKF type, for example 'Architecture'.")] = None,
    status: Annotated[list[str] | None, typer.Option("--status", help="draft, stable, or deprecated.")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Required tag. Repeat it.")] = None,
    category: Annotated[list[str] | None, typer.Option("--category", help="Top-level directory.")] = None,
    as_json: JsonOption = False,
) -> None:
    """List the knowledge concepts."""
    workspace = _workspace()
    statuses = _check_values(status, LIFECYCLE_STATUSES, "status")
    concepts = workspace.bundle.select(
        types=tuple(type_ or ()), statuses=statuses, tags=tuple(tag or ()), categories=tuple(category or ())
    )
    if as_json:
        _print_json([concept.summary(workspace.config.rel(concept.path)) for concept in concepts])
        return
    if not concepts:
        typer.echo("No concepts match.")
        return
    rows = [[concept.id, concept.type, concept.status, concept.title] for concept in concepts]
    typer.echo(_table(rows, ["ID", "TYPE", "STATUS", "TITLE"]))


@knowledge_app.command("search")
@handle_errors
def knowledge_search(
    query: Annotated[str, typer.Argument(help="The search terms. A concept must contain all terms.")],
    type_: Annotated[list[str] | None, typer.Option("--type", help="OKF type. Repeat it.")] = None,
    status: Annotated[list[str] | None, typer.Option("--status", help="draft, stable, or deprecated.")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Required tag. Repeat it.")] = None,
    path: PathOption = None,
    regex: RegexOption = False,
    limit: LimitOption = 20,
    max_lines: LinesOption = 5,
    as_json: JsonOption = False,
) -> None:
    """Search the knowledge concepts."""
    statuses = _check_values(status, LIFECYCLE_STATUSES, "status")
    filters = SearchFilters(statuses=statuses, tags=tuple(tag or ()), types=tuple(type_ or ()))
    workspace = _workspace()
    from .search import parse_query

    matches = workspace.search_knowledge(parse_query(query, regex), filters, regex=regex, path_glob=path)
    _show_matches(matches, limit, max_lines, as_json)


@knowledge_app.command("show")
@handle_errors
def knowledge_show(
    concept_id: Annotated[str, typer.Argument(help="The concept ID, for example 'domain/match-scoreboard'.")],
    as_json: JsonOption = False,
) -> None:
    """Show a concept, its links, and the concepts that link to it."""
    workspace = _workspace()
    bundle = workspace.bundle
    concept = bundle.get(concept_id)
    links = bundle.links(concept)
    backlinks = bundle.backlinks(concept)
    rel = workspace.config.rel(concept.path)
    if as_json:
        data = concept.summary(rel)
        data.update(
            meta=concept.meta,
            body=concept.body,
            links={"concepts": links.concepts, "files": links.files, "external": links.external},
            backlinks=backlinks,
        )
        _print_json(data)
        return
    typer.echo(f"# {concept.id}  ({rel})")
    typer.echo(f"Trust tier: {concept.trust_tier}. Status: {concept.status}.")
    typer.echo(f"Links to concepts: {', '.join(links.concepts) or '-'}")
    typer.echo(f"Linked from: {', '.join(backlinks) or '-'}")
    typer.echo("")
    typer.echo(concept.path.read_text(encoding="utf-8").rstrip("\n"))


@knowledge_app.command("validate")
@handle_errors
def knowledge_validate(as_json: JsonOption = False, strict: StrictOption = False) -> None:
    """Validate the OKF bundle: metadata, required fields, IDs, links, source paths, and lifecycle values."""
    _report(_workspace().validate_knowledge(), as_json, strict, "knowledge validate")


@knowledge_app.command("index")
@handle_errors
def knowledge_index(as_json: JsonOption = False) -> None:
    """Write the index.md file of each directory below the bundle root. The root index.md does not change."""
    workspace = _workspace()
    changed = [workspace.config.rel(path) for path in workspace.bundle.write_indexes()]
    if as_json:
        _print_json({"changed": changed})
    else:
        typer.echo("\n".join(f"wrote {path}" for path in changed) or "All index files are current.")


# Task commands


def _task_rows(workspace: Workspace, tasks: list[Task]) -> str:
    ready = {task.id for task in workspace.tasks.ready()}
    rows = []
    for task in tasks:
        status = task.status + (" (ready)" if task.id in ready else "") + (" [archived]" if task.archived else "")
        rows.append([task.id, status, task.priority, task.type, task.area, task.title])
    return _table(rows, ["ID", "STATUS", "PRIORITY", "TYPE", "AREA", "TITLE"])


def _show_tasks(workspace: Workspace, tasks: list[Task], as_json: bool) -> None:
    if as_json:
        _print_json([task.summary(workspace.config.rel(task.path)) for task in tasks])
    elif not tasks:
        typer.echo("No tasks match.")
    else:
        typer.echo(_task_rows(workspace, tasks))


def _task_result(workspace: Workspace, task: Task, verb: str, as_json: bool) -> None:
    if as_json:
        _print_json(task.summary(workspace.config.rel(task.path)))
    else:
        typer.echo(f"{verb} {task.id}: {task.title} ({task.status}) -> {workspace.config.rel(task.path)}")


StatusFilter = Annotated[list[str] | None, typer.Option("--status", help="Task status. Repeat it.")]
TypeFilter = Annotated[list[str] | None, typer.Option("--type", help="Task type. Repeat it.")]
PriorityFilter = Annotated[list[str] | None, typer.Option("--priority", help="Task priority. Repeat it.")]
AreaFilter = Annotated[list[str] | None, typer.Option("--area", help="Task area. Repeat it.")]
TagFilter = Annotated[list[str] | None, typer.Option("--tag", help="Required tag. Repeat it.")]


@task_app.command("list")
@handle_errors
def task_list(
    status: StatusFilter = None,
    type_: TypeFilter = None,
    priority: PriorityFilter = None,
    area: AreaFilter = None,
    tag: TagFilter = None,
    epic: Annotated[str | None, typer.Option("--epic", help="Epic ID.")] = None,
    include_archive: Annotated[bool, typer.Option("--all", help="Also list the archived tasks.")] = False,
    as_json: JsonOption = False,
) -> None:
    """List the tasks. The order is priority, then ID."""
    workspace = _workspace()
    tasks = workspace.tasks.select(
        statuses=_check_values(status, TASK_STATUSES, "status"),
        types=_check_values(type_, TASK_TYPES, "type"),
        priorities=_check_values(priority, PRIORITIES, "priority"),
        areas=tuple(area or ()),
        tags=tuple(tag or ()),
        epic=epic,
        include_archive=include_archive,
    )
    _show_tasks(workspace, tasks, as_json)


@task_app.command("search")
@handle_errors
def task_search(
    query: Annotated[str, typer.Argument(help="The search terms. A task must contain all terms.")],
    status: StatusFilter = None,
    type_: TypeFilter = None,
    priority: PriorityFilter = None,
    area: AreaFilter = None,
    tag: TagFilter = None,
    include_archive: Annotated[bool, typer.Option("--all", help="Also search the archived tasks.")] = False,
    regex: RegexOption = False,
    limit: LimitOption = 20,
    max_lines: LinesOption = 5,
    as_json: JsonOption = False,
) -> None:
    """Search the open task files. Give --all to search the archived tasks too."""
    from .search import parse_query

    filters = SearchFilters(
        statuses=_check_values(status, TASK_STATUSES, "status"),
        types=_check_values(type_, TASK_TYPES, "type"),
        priorities=_check_values(priority, PRIORITIES, "priority"),
        areas=tuple(area or ()),
        tags=tuple(tag or ()),
        include_archive=include_archive,
    )
    matches = _workspace().search_tasks(parse_query(query, regex), filters, regex=regex)
    _show_matches(matches, limit, max_lines, as_json)


@task_app.command("ready")
@handle_errors
def task_ready(as_json: JsonOption = False) -> None:
    """List the pending tasks whose dependencies are all completed."""
    workspace = _workspace()
    _show_tasks(workspace, workspace.tasks.ready(), as_json)


@task_app.command("show")
@handle_errors
def task_show(
    task_id: Annotated[str, typer.Argument(help="The task ID, for example TASK-001.")],
    as_json: JsonOption = False,
) -> None:
    """Show a task, its dependency state, and its acceptance criteria."""
    workspace = _workspace()
    task = workspace.tasks.find(task_id)
    unmet = workspace.tasks.unmet_dependencies(task)
    ready = task.status == "pending" and not unmet and not task.archived
    criteria = task.criteria()
    if as_json:
        data = task.summary(workspace.config.rel(task.path))
        data.update(
            ready=ready,
            unmet_dependencies=unmet,
            criteria=[{"number": i, "checked": done, "text": text} for i, (done, text) in enumerate(criteria, start=1)],
            body=task.body,
        )
        _print_json(data)
        return
    checked = sum(1 for done, _ in criteria if done)
    typer.echo(f"# {task.id}  ({workspace.config.rel(task.path)})")
    typer.echo(f"Ready: {'yes' if ready else 'no'}. Unmet dependencies: {', '.join(unmet) or '-'}.")
    typer.echo(f"Acceptance criteria: {checked} of {len(criteria)} checked.")
    typer.echo("")
    typer.echo(task.path.read_text(encoding="utf-8").rstrip("\n"))


_PARTS_HELP = ", ".join(f"'### {name}'" for name in DESCRIPTION_PARTS)
DescriptionOption = Annotated[
    str | None, typer.Option("--description", help=f"The description. It needs the parts {_PARTS_HELP}.")
]
DescriptionFileOption = Annotated[
    Path | None, typer.Option("--description-file", help="A UTF-8 Markdown file with the description.")
]


def _description(text: str | None, file: Path | None) -> str | None:
    if file is None:
        return text
    if text is not None:
        raise ProjectError("Give --description or --description-file, not both.")
    try:
        return file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ProjectError(f"Cannot read the description file {file}: {exc}.") from exc


@task_app.command("create")
@handle_errors
def task_create(
    title: Annotated[str, typer.Option("--title", help="A short title. Use the imperative form.")],
    type_: Annotated[str, typer.Option("--type", help=f"One of: {', '.join(TASK_TYPES)}.")],
    area: Annotated[str, typer.Option("--area", help="The area. See [tasks].areas in project.toml.")],
    criterion: Annotated[list[str], typer.Option("--criterion", help="An acceptance criterion. Repeat it.")],
    description: DescriptionOption = None,
    description_file: DescriptionFileOption = None,
    priority: Annotated[str, typer.Option("--priority", help=f"One of: {', '.join(PRIORITIES)}.")] = "medium",
    tag: Annotated[list[str] | None, typer.Option("--tag", help="A tag. Repeat it.")] = None,
    depends_on: Annotated[list[str] | None, typer.Option("--depends-on", help="A task ID. Repeat it.")] = None,
    knowledge: Annotated[list[str] | None, typer.Option("--knowledge", help="A concept ID. Repeat it.")] = None,
    source: Annotated[list[str] | None, typer.Option("--source", help="A workspace-relative path. Repeat it.")] = None,
    epic: Annotated[str | None, typer.Option("--epic", help="An epic ID.")] = None,
    allow_duplicate: Annotated[
        bool, typer.Option("--allow-duplicate", help="Create the task also when an open task has the same title.")
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Create a task with the status 'pending'. Search the existing tasks first."""
    workspace = _workspace()
    task = workspace.tasks.create(
        title=title,
        task_type=type_,
        area=area,
        description=_description(description, description_file) or "",
        criteria=criterion,
        priority=priority,
        tags=tag,
        depends_on=depends_on,
        knowledge=knowledge,
        sources=source,
        epic=epic,
        allow_duplicate=allow_duplicate,
    )
    _task_result(workspace, task, "created", as_json)


@task_app.command("update")
@handle_errors
def task_update(
    task_id: Annotated[str, typer.Argument(help="The task ID.")],
    status: Annotated[str | None, typer.Option("--status", help="pending, in_progress, blocked, or cancelled.")] = None,
    priority: Annotated[str | None, typer.Option("--priority", help=f"One of: {', '.join(PRIORITIES)}.")] = None,
    type_: Annotated[str | None, typer.Option("--type", help=f"One of: {', '.join(TASK_TYPES)}.")] = None,
    area: Annotated[str | None, typer.Option("--area", help="The new area.")] = None,
    title: Annotated[str | None, typer.Option("--title", help="The new title.")] = None,
    epic: Annotated[str | None, typer.Option("--epic", help="The epic ID. An empty value removes it.")] = None,
    description: DescriptionOption = None,
    description_file: DescriptionFileOption = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Add a tag. Repeat it.")] = None,
    remove_tag: Annotated[list[str] | None, typer.Option("--remove-tag", help="Remove a tag.")] = None,
    depends_on: Annotated[list[str] | None, typer.Option("--depends-on", help="Add a dependency.")] = None,
    remove_dependency: Annotated[
        list[str] | None, typer.Option("--remove-dependency", help="Remove a dependency.")
    ] = None,
    knowledge: Annotated[list[str] | None, typer.Option("--knowledge", help="Add a concept ID.")] = None,
    remove_knowledge: Annotated[
        list[str] | None, typer.Option("--remove-knowledge", help="Remove a concept ID.")
    ] = None,
    source: Annotated[list[str] | None, typer.Option("--source", help="Add a source path.")] = None,
    remove_source: Annotated[list[str] | None, typer.Option("--remove-source", help="Remove a source path.")] = None,
    check: Annotated[list[int] | None, typer.Option("--check", help="Check acceptance criterion N (1-based).")] = None,
    uncheck: Annotated[list[int] | None, typer.Option("--uncheck", help="Uncheck acceptance criterion N.")] = None,
    note: Annotated[str | None, typer.Option("--note", help="Add a dated line to the implementation notes.")] = None,
    keep: Annotated[
        bool, typer.Option("--keep", help="With --status cancelled: keep the task file out of the archive.")
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Change the fields that you give. The command does not change other data.

    A task set to 'cancelled' moves to the archive (unless --keep is given).
    """
    workspace = _workspace()
    task = workspace.tasks.update(
        task_id,
        status=status,
        priority=priority,
        task_type=type_,
        area=area,
        title=title,
        description=_description(description, description_file),
        epic=epic,
        add_tags=tag,
        remove_tags=remove_tag,
        add_dependencies=depends_on,
        remove_dependencies=remove_dependency,
        add_knowledge=knowledge,
        remove_knowledge=remove_knowledge,
        add_sources=source,
        remove_sources=remove_source,
        check=check,
        uncheck=uncheck,
        note=note,
        archive=not keep,
    )
    _task_result(workspace, task, "updated", as_json)


@task_app.command("complete")
@handle_errors
def task_complete(
    task_id: Annotated[str, typer.Argument(help="The task ID.")],
    note: Annotated[str | None, typer.Option("--note", help="The implementation results.")] = None,
    keep: Annotated[bool, typer.Option("--keep", help="Keep the task file out of the archive.")] = False,
    as_json: JsonOption = False,
) -> None:
    """Complete a task and move it to the archive.

    All dependencies must be completed, all acceptance criteria must be checked, and the task must have
    implementation notes (give them with --note).
    """
    workspace = _workspace()
    task = workspace.tasks.complete(task_id, note=note, archive=not keep)
    _task_result(workspace, task, "completed", as_json)


@task_app.command("reopen")
@handle_errors
def task_reopen(
    task_id: Annotated[str, typer.Argument(help="The task ID.")],
    note: Annotated[str | None, typer.Option("--note", help="Why the task is opened again.")] = None,
    as_json: JsonOption = False,
) -> None:
    """Open a completed or cancelled task again: move it out of the archive and set the status to pending."""
    workspace = _workspace()
    task = workspace.tasks.reopen(task_id, note=note)
    _task_result(workspace, task, "reopened", as_json)


@task_app.command("archive")
@handle_errors
def task_archive(as_json: JsonOption = False) -> None:
    """Move all completed and cancelled tasks to the archive."""
    workspace = _workspace()
    moved = workspace.tasks.archive_closed()
    if as_json:
        _print_json([task.id for task in moved])
    else:
        typer.echo("\n".join(f"archived {task.id}" for task in moved) or "No closed tasks to archive.")


@task_app.command("validate")
@handle_errors
def task_validate(as_json: JsonOption = False, strict: StrictOption = False) -> None:
    """Validate the task files: IDs, required fields, status values, dependencies, and duplicates."""
    _report(_workspace().validate_tasks(), as_json, strict, "task validate")


@task_app.command("index")
@handle_errors
def task_index() -> None:
    """Write the task index file again from the task files."""
    workspace = _workspace()
    changed = workspace.tasks.write_index()
    path = workspace.config.rel(workspace.tasks.index_path)
    typer.echo(f"wrote {path}" if changed else f"{path} is current.")


@task_app.command("board")
@handle_errors
def task_board(
    epic: Annotated[str | None, typer.Option("--epic", help="Show only the tasks of this epic.")] = None,
    area: AreaFilter = None,
    done: Annotated[
        int, typer.Option("--done", min=0, help="How many recently closed tasks to show. 0 hides the column.")
    ] = 5,
    watch: Annotated[
        float | None,
        typer.Option("--watch", min=1, help="Redraw the board every N seconds until Ctrl+C."),
    ] = None,
) -> None:
    """Show a kanban board of the tasks: Blocked, Pending, Ready, In progress, Done.

    Read-only. Change tasks with `project task update` / `complete`; with --watch the board follows the changes.
    """
    from rich.console import Console

    from .board import build_columns
    from .board import render_board

    def draw():
        workspace = _workspace()
        store = workspace.tasks
        if epic:
            title = f"{store.find_epic(epic).id}: {store.find_epic(epic).title}"
        else:
            title = workspace.config.name or "Tasks"
        columns = build_columns(store, epic=epic, areas=tuple(area or ()), done_limit=done)
        return render_board(store, columns, title=title)

    console = Console()
    if watch is None:
        console.print(draw())
        return
    import time

    from rich.live import Live

    try:
        with Live(draw(), console=console, screen=True, auto_refresh=False) as live:
            while True:
                time.sleep(watch)
                live.update(draw(), refresh=True)
    except KeyboardInterrupt:
        pass


@task_app.command("graph")
@handle_errors
def task_graph(
    status: StatusFilter = None,
    area: AreaFilter = None,
    epic: Annotated[str | None, typer.Option("--epic", help="Show only the tasks of this epic.")] = None,
    include_archive: Annotated[bool, typer.Option("--all", help="Also show the archived tasks.")] = False,
    no_epics: Annotated[bool, typer.Option("--no-epics", help="Do not group the tasks by epic.")] = False,
    markdown: Annotated[bool, typer.Option("--markdown", help="Wrap the chart in a ```mermaid block.")] = False,
    output: Annotated[
        str | None,
        typer.Option("--output", help="Write a Markdown file with the chart (for a preview), e.g. .tasks/graph.md."),
    ] = None,
) -> None:
    """Show the active tasks and their dependencies as a Mermaid flowchart.

    An arrow goes from a dependency to the task that waits for it. Archived dependencies of the shown tasks are
    drawn as dashed context nodes. Node states: ready, pending, in_progress, blocked, completed, cancelled.
    """
    from pathlib import Path

    workspace = _workspace()
    store = workspace.tasks
    if epic:
        store.find_epic(epic)
    tasks = store.select(
        statuses=_check_values(status, TASK_STATUSES, "status"),
        areas=tuple(area or ()),
        epic=epic,
        include_archive=include_archive,
    )
    if not tasks:
        raise ProjectError("No tasks match. Change the filters, or give --all to include the archive.")
    chart = store.render_graph(tasks, show_epics=not no_epics)
    fenced = f"```mermaid\n{chart}```\n"
    if output:
        target = Path(output)
        if not target.is_absolute():
            target = workspace.config.root / target
        target.parent.mkdir(parents=True, exist_ok=True)
        scope = f" of {epic.upper()}" if epic else ""
        marker = "<!-- Generated by `project task graph`. Do not change it by hand. -->"
        text = f"# Task dependencies{scope}\n\n{marker}\n\n{fenced}"
        target.write_text(text, encoding="utf-8", newline="\n")
        typer.echo(f"wrote {workspace.config.rel(target)}")
    else:
        typer.echo(fenced if markdown else chart, nl=False)


# Epic commands


@epic_app.command("list")
@handle_errors
def epic_list(as_json: JsonOption = False) -> None:
    """List the epics and the number of tasks in each epic."""
    workspace = _workspace()
    epics = sorted(workspace.tasks.epics, key=lambda epic: epic.id)
    counts = {epic.id: sum(1 for task in workspace.tasks.tasks if task.epic == epic.id) for epic in epics}
    if as_json:
        _print_json([{**epic.summary(workspace.config.rel(epic.path)), "tasks": counts[epic.id]} for epic in epics])
    elif not epics:
        typer.echo("No epics.")
    else:
        typer.echo(
            _table([[e.id, e.status, str(counts[e.id]), e.title] for e in epics], ["ID", "STATUS", "TASKS", "TITLE"])
        )


@epic_app.command("create")
@handle_errors
def epic_create(
    title: Annotated[str, typer.Option("--title", help="A short title.")],
    description: Annotated[str, typer.Option("--description", help="The goal of the epic.")],
    as_json: JsonOption = False,
) -> None:
    """Create an epic."""
    workspace = _workspace()
    epic = workspace.tasks.create_epic(title=title, description=description)
    _task_result(workspace, epic, "created", as_json)


@epic_app.command("update")
@handle_errors
def epic_update(
    epic_id: Annotated[str, typer.Argument(help="The epic ID.")],
    status: Annotated[str, typer.Option("--status", help=f"One of: {', '.join(EPIC_STATUSES)}.")],
    as_json: JsonOption = False,
) -> None:
    """Change the status of an epic.

    'completed' and 'cancelled' are refused while the epic has open tasks.
    """
    workspace = _workspace()
    epic = workspace.tasks.set_epic_status(epic_id, status)
    _task_result(workspace, epic, "updated", as_json)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except ValueError:
                pass
    app()


if __name__ == "__main__":
    main()
