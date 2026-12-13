"""A read-only kanban board of the tasks for the terminal (Rich)."""

from __future__ import annotations

from dataclasses import dataclass

from rich.console import Group
from rich.console import RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .tasks import Task
from .tasks import TaskStore
from .tasks import sort_tasks


@dataclass
class Column:
    key: str
    title: str
    style: str
    tasks: list[Task]


PRIORITY_STYLES = {"critical": "bold red", "high": "yellow", "medium": "white", "low": "dim"}


def build_columns(
    store: TaskStore,
    *,
    epic: str | None = None,
    areas: tuple[str, ...] = (),
    done_limit: int = 5,
) -> list[Column]:
    """Group the tasks into the board columns.

    Open tasks: Blocked, Pending (waits for a dependency), Ready (can start now), In progress.
    Done: the `done_limit` most recently closed tasks (completed or cancelled, archive included).
    """
    tasks = store.select(epic=epic, areas=areas, include_archive=True)
    ready = {task.id for task in store.ready()}
    open_tasks = [task for task in tasks if not task.is_closed]
    closed = sorted(
        (task for task in tasks if task.is_closed), key=lambda task: str(task.meta.get("updated") or ""), reverse=True
    )
    columns = [
        Column("blocked", "Blocked", "red", [t for t in open_tasks if t.status == "blocked"]),
        Column(
            "pending", "Pending", "bright_black", [t for t in open_tasks if t.status == "pending" and t.id not in ready]
        ),
        Column("ready", "Ready", "green", [t for t in open_tasks if t.id in ready]),
        Column("in_progress", "In progress", "blue", [t for t in open_tasks if t.status == "in_progress"]),
    ]
    columns = [Column(c.key, c.title, c.style, sort_tasks(c.tasks)) for c in columns]
    if done_limit > 0:
        columns.append(Column("done", "Done", "bright_black", closed[:done_limit]))
    return columns


def _card(store: TaskStore, task: Task) -> Panel:
    lines = Text()
    lines.append(task.title + "\n", style="bold" if not task.is_closed else "dim")
    meta = [task.area]
    if task.epic:
        meta.append(task.epic)
    lines.append(" · ".join(item for item in meta if item) + "\n", style="cyan")
    criteria = task.criteria()
    if criteria:
        done = sum(1 for checked, _ in criteria if checked)
        style = "green" if done == len(criteria) else "white"
        lines.append(f"criteria {done}/{len(criteria)}", style=style)
    if task.is_closed:
        lines.append(f"\n{task.status}", style="dim")
    else:
        unmet = store.unmet_dependencies(task)
        if unmet:
            lines.append("\nwaits: " + ", ".join(unmet), style="yellow")
    if task.status == "blocked":
        reason = _last_note(task)
        if reason:
            lines.append("\n" + reason, style="red")
    title = Text(task.id, style="bold")
    title.append(f" {task.priority}", style=PRIORITY_STYLES.get(task.priority, "white"))
    border = "bright_black" if task.is_closed else PRIORITY_STYLES.get(task.priority, "white").split()[-1]
    return Panel(lines, title=title, title_align="left", border_style=border, padding=(0, 1))


def _last_note(task: Task, limit: int = 80) -> str:
    notes = [line.strip() for line in task.notes() if line.strip().startswith("- ")]
    if not notes:
        return ""
    text = notes[-1][2:]
    text = text.split(": ", 1)[1] if ": " in text[:14] else text  # drop the date prefix
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_board(store: TaskStore, columns: list[Column], *, title: str = "Tasks") -> RenderableType:
    table = Table(expand=True, show_lines=False, box=None, padding=(0, 1), title=title, title_style="bold")
    for column in columns:
        table.add_column(
            Text(f"{column.title} ({len(column.tasks)})", style=f"bold {column.style}"),
            ratio=1,
            overflow="fold",
            vertical="top",
        )
    cells: list[RenderableType] = []
    for column in columns:
        if column.tasks:
            cells.append(Group(*(_card(store, task) for task in column.tasks)))
        else:
            cells.append(Text("—", style="dim"))
    table.add_row(*cells)
    return table
